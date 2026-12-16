"""The bring-up's end-to-end dry run on a machine with a hidden truth (docs/bringup.md "Runbook").

    sh tools/run.sh -m 2 -o design/out/bringup/dry 4 uv run python -m ident.dryrun --dir design/out/bringup/dry [--seed 0] [--case mix]

1. every step of `ident.bringup` in order, `--sim`, on a machine whose zero errors, drive, camera (where, how late), wiring, balls
   and wall the steps are not told (ident/truth.py) -> calibration JSON;
2. how close each recovered number came to the hidden truth;
3. Balance on that machine, the host calibrated by calibration JSON (`Applied`) against the same host uncalibrated,
   and against the sim as the benches draw it.
Exit status 0 if the steps passed and the calibrated host does what the criteria below say.
"""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path

import numpy as np

from core import procpool
from core import durable
from . import bringup
from core import paths
from host.cal.calfile import CalFile
from core.rig import rig_of
from space.cores import workers
from host.rules.applied import Applied

BALANCE_MM = 3.0  # mm: the final ball radius Balance must hold under


def _inverse(legmap, sign):
    """host/cal/calib.py's (legmap[leg] = address, sign[leg]) as the truth states it: (leg_of_address, sign_of_address)."""
    if not legmap or not sign:
        return None
    leg_of = [legmap.index(a + 1) for a in range(6)]
    return leg_of, [sign[leg] for leg in leg_of]


def recovered(cal: CalFile, truth) -> dict:
    """How close each recovered number is to the hidden truth."""
    from hw.camera import Camera  # lazy: defers numba

    from host.cal import calibrate as C  # lazy: defers numba
    from host.cal import extrinsics as X  # lazy: defers cv2/numba
    from host.cal.homing import Homing  # lazy: defers numba
    from .step_can import cold  # lazy: defers coal/mujoco/numba/scipy

    rig = rig_of()
    from kin.crank import CrankIK  # lazy: defers numba

    ik, w, out = CrankIK(rig), truth.world, {}
    out["leg table exact"] = _inverse(cal.get("legmap"), cal.get("sign")) == (list(truth.perm), list(truth.sign))
    turn = 2 * np.pi / rig["gearbox"]["ratio"]
    k_true = np.floor((cold(w.zero, w.ball)[3] - w.zero) / turn).astype(int).tolist()
    out["turn counts exact"] = cal.get("homing", {}).get("turns") == k_true
    z = np.asarray(cal.get("zero"))
    h = Homing(ik)
    left = np.array([h.stands(sp, w.zero, trim=z) - sp for sp in C.TESTS])
    out["zero error per crank: rms / max (deg)"] = [
        float(np.degrees(np.sqrt(np.mean((w.zero - z) ** 2)))),
        float(np.degrees(np.abs(w.zero - z).max())),
    ]
    out["plate pose left over the test poses: max (mm, deg)"] = [
        float(np.abs(left[:, :3]).max()),
        float(np.abs(left[:, 3:]).max()),
    ]
    cam0, d = Camera(rig), np.asarray(cal.get("camera")["delta"])
    out["camera: plate-plane error rms at the plate / at 60 mm (mm)"] = [
        X.plate_error(X.moved(cam0, w.cam), X.moved(cam0, d), height=hh)["rms"] for hh in (0.0, 60.0)
    ]
    out["camera if left at the rig (mm)"] = X.plate_error(X.moved(cam0, w.cam), cam0)["rms"]
    out["latency: estimate - truth (ms)"] = 1e3 * (cal.get("latency")["tau"] - w.camera.latency)
    sv = cal.get("servo")
    out["servo: kp, kv, J0 vs truth (ratio); td (ms)"] = [
        sv["kp"] / w.servo["kp"],
        sv["kv"] / w.servo["kv"],
        sv["j0"] / w.j0,
        1e3 * (sv["td"] - w.servo["td"]),
    ]
    out["camera noise: estimate / truth (px)"] = [cal.get("camera")["noise_px"], w.camera.noise_px]
    return out


def _arm(truth_json, cal_path):
    from .truth import Truth  # lazy: defers coal/mujoco/numba/scipy

    return Truth.from_json(truth_json), (Applied.load(cal_path) if cal_path else None)


def balance_job(a) -> dict:
    from . import suite  # lazy: defers cv2/numba
    from host.cal.calibrate import HOME  # lazy: defers numba
    from .sessions import balance_run  # lazy: defers coal/mujoco/numba/scipy
    from .sim import World, balance_at  # lazy: defers coal/mujoco/numba/scipy

    arm, tj, cp, seed = a
    if arm == "ref":
        log = balance_at(World(seed=seed), HOME, 3.0, None, (60.0, -40.0))
    else:
        t, ap = _arm(tj, cp)
        log = balance_run(replace(t.world, seed=seed), ap)
    m = suite.balance_metrics({"t": log["t"], "pos": log["pos"], "cmd": log["cmd"]})
    return {
        "arm": arm,
        "seed": seed,
        "settle": m["settle"],
        "max_r": m["max_r"],
        "final_mm": m["final_rms"],
        "peak_tilt": m["peak_tilt"],
    }


def sessions(d: Path, truth, a, pool) -> dict:
    cal_path = str(d / "calibration.json")
    tj = truth.to_json()
    arms = {"ref": None, "uncal": None, "cal": cal_path}
    bal = list(
        pool.map(
            balance_job, [(k, tj, None if k != "cal" else cal_path, s) for k in arms for s in range(a.balance_seeds)]
        )
    )
    out: dict = {"balance": {}}
    for k in arms:
        b = [x for x in bal if x["arm"] == k]
        out["balance"][k] = {
            "settle_s": float(np.mean([x["settle"] for x in b])),
            "final_mm_max": max(x["final_mm"] for x in b),
            "max_r_mm": max(x["max_r"] for x in b),
            "peak_tilt_deg": max(x["peak_tilt"] for x in b),
            "n": len(b),
        }
    out["raw"] = {"balance": bal}
    return out


def verdict(s: dict, a) -> dict:
    b = s["balance"]["cal"]
    return {"balance holds (final r under %.0f mm, every seed)" % BALANCE_MM: b["final_mm_max"] < BALANCE_MM}


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--dir", type=Path, default=paths.out_dir("bringup", "dry"))
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--case", default="mix")
    ap.add_argument(
        "--reuse", action="store_true", help="the steps are done already in --dir: only compare and run the sessions"
    )
    ap.add_argument("--balance-seeds", type=int, default=6)
    a = ap.parse_args()
    if not a.reuse:
        code = bringup.main(["all", "--sim", "--dir", str(a.dir), "--seed", str(a.seed), "--case", a.case])
        if code != 0:
            print(f"dry run: a step stopped with status {code}")
            return code
    from .truth import Truth  # lazy: defers coal/mujoco/numba/scipy

    cal, truth = CalFile(a.dir / "calibration.json", "sim"), Truth.load(a.dir / "truth.json")
    rec = recovered(cal, truth)
    print("\n== recovered vs the hidden truth")
    for k, v in rec.items():
        print(f"  {k}: {v if isinstance(v, (bool, dict, str)) else np.round(v, 4).tolist()}")
    with procpool.pool(workers()) as pool:
        s = sessions(a.dir, truth, a, pool)
    print(
        "\n== sessions on the hidden machine (ref: the sim as the benches draw it; uncal: this machine, nominal host; cal: this machine, calibrated host)"
    )
    for mode in ("balance",):
        for k, v in s[mode].items():
            print(f"  {mode:8s} {k:6s} {v}")
    v = verdict(s, a)
    print("\n== criteria")
    for k, ok in v.items():
        print(f"  [{'ok' if ok else 'FAIL'}] {k}")
    durable.replace_file(
        a.dir / "dryrun.json",
        json.dumps({"recovered": rec, "sessions": s, "verdict": v}, default=float, indent=1).encode(),
    )
    return 0 if all(v.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
