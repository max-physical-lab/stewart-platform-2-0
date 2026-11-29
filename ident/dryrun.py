"""The bring-up's end-to-end dry run on a machine with a hidden truth (docs/bringup.md "Runbook").

    sh tools/run.sh -m 2 -o design/out/bringup/dry 4 uv run python -m ident.dryrun [--seed 0] [--case mix] [--dir D]

1. every step of `ident.bringup` in order, `--sim`, on a machine whose zero errors, drive, camera (where, how late), wiring, balls
   and wall the steps are not told (ident/truth.py) -> calibration.json;
2. how close each recovered number came to the hidden truth;
3. Balance, Catch and Rally on that machine, the host calibrated by calibration.json (`Applied`) against the same host uncalibrated,
   and against the sim as the benches draw it (Catch: the frontier's bring-up-calibrated level, σ ×0.0577; Rally: rally.bench).
Exit status 0 if the steps passed and the calibrated host does what the criteria below say.
"""

from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
from concurrent.futures import ProcessPoolExecutor
from dataclasses import replace
from pathlib import Path

import numpy as np

from . import bringup
from .calfile import CalFile

LEVEL_SCALE = 0.0577  # catching-frontier.md: the level error after bring-up (σ ×0.0577 = 0.09 deg), the frontier's "calibrated" headline
BALANCE_MM, CATCH_PTS, RALLY_HITS = 3.0, 5.0, 50  # final r under it; the calibrated catch rate within this of the ref arm's; hits per rally
POINTS = {"balls": ("golf", "pingpong"), "h": (100.0, 300.0, 1000.0), "r": (0.0, 40.0, 80.0), "phi": (0.0, 30.0)}


def _inverse(legmap, sign):
    """host/calib.py's (legmap[leg] = address, sign[leg]) as the truth states it: (leg_of_address, sign_of_address)."""
    if not legmap or not sign:
        return None
    leg_of = [legmap.index(a + 1) for a in range(6)]
    return leg_of, [sign[leg] for leg in leg_of]


def recovered(cal: CalFile, truth) -> dict:
    """How close each recovered number is to the hidden truth."""
    from balance.ball import BALLS
    from balance.camera import Camera

    from . import calibrate as C
    from . import extrinsics as X
    from host.applied import Applied
    from .homing import Homing
    from .step_can import cold
    rig = json.loads(Path("web/assets/rig.json").read_text())
    from balance.kin import CrankIK
    ik, w, ap, out = CrankIK(rig), truth.world, Applied.load(cal), {}
    out["leg table exact"] = _inverse(cal.get("legmap"), cal.get("sign")) == (list(truth.perm), list(truth.sign))
    turn = 2 * np.pi / rig["gearbox"]["ratio"]
    k_true = np.floor((cold(w.zero, w.ball)[3] - w.zero) / turn).astype(int).tolist()
    out["turn counts exact"] = cal.get("homing", {}).get("turns") == k_true
    z = np.asarray(cal.get("zero"))
    h = Homing(ik)
    left = np.array([h.stands(sp, w.zero, trim=z) - sp for sp in C.TESTS])
    out["zero error per crank: rms / max (deg)"] = [float(np.degrees(np.sqrt(np.mean((w.zero - z) ** 2)))), float(np.degrees(np.abs(w.zero - z).max()))]
    out["plate pose left over the test poses: max (mm, deg)"] = [float(np.abs(left[:, :3]).max()), float(np.abs(left[:, 3:]).max())]
    cam0, d = Camera(rig), np.asarray(cal.get("camera")["delta"])
    out["camera: plate-plane error rms at the plate / at 60 mm (mm)"] = [X.plate_error(X.moved(cam0, w.cam), X.moved(cam0, d), height=hh)["rms"] for hh in (0.0, 60.0)]
    out["camera if left at the rig (mm)"] = X.plate_error(X.moved(cam0, w.cam), cam0)["rms"]
    out["latency: estimate - truth (ms)"] = 1e3 * (cal.get("latency")["tau"] - w.camera.latency)
    sv = cal.get("servo")
    out["servo: kp, kv, J0 vs truth (ratio); td (ms)"] = [sv["kp"] / w.servo["kp"], sv["kv"] / w.servo["kv"], sv["j0"] / w.j0, 1e3 * (sv["td"] - w.servo["td"])]
    out["camera noise: estimate / truth (px)"] = [cal.get("camera")["noise_px"], w.camera.noise_px]
    out["ball e vs truth (ratio of fitted to true scale)"] = {n: ap.ball(BALLS[n]).restitution / (BALLS[n].restitution * truth.ball[n]["e"]) for n in ap.balls or {}}
    wl, tw = cal.get("rally")["wall"], truth.wall
    out["wall: distance (mm), azimuth (deg) vs truth; e_w est / truth"] = [1e3 * (wl["distance"] - tw["distance"]), wl["azimuth"] - tw["azimuth"], wl["e"], tw["e"]]
    return out


def _arm(truth_json, cal_path):
    from host.applied import Applied
    from .truth import Truth
    return Truth.from_json(truth_json), (Applied.load(cal_path) if cal_path else None)


def balance_job(a) -> dict:
    from . import suite
    from .calibrate import HOME
    from .sessions import balance_run
    from .sim import World, balance_at
    arm, tj, cp, seed = a
    if arm == "ref":
        log = balance_at(World(seed=seed), HOME, 3.0, None, (60.0, -40.0))
    else:
        t, ap = _arm(tj, cp)
        log = balance_run(replace(t.world, seed=seed), ap)
    m = suite.balance_metrics({"t": log["t"], "pos": log["pos"], "cmd": log["cmd"]})
    return {"arm": arm, "seed": seed, "settle": m["settle"], "max_r": m["max_r"], "final_mm": m["final_rms"], "peak_tilt": m["peak_tilt"]}


def catch_job(a) -> dict:
    from balance.ball import BALLS
    from balance.sensor import CameraSpec
    from catching import frontier
    from catching.trial import run
    from host.catchspec import CatchSpec

    from .sessions import hidden_for
    arm, tj, cp, c = a
    try:
        if arm == "ref":
            m = frontier.trial(("default", {**c, "level": [x * LEVEL_SCALE for x in c["level"]]}))
            return {"arm": arm, "ball": c["ball"], "h": c["h"], "r": c["r"], "lost": bool(m["lost"])}
        t, ap = _arm(tj, cp)
        b = BALLS[c["ball"]]
        truth = replace(b, restitution=b.restitution * t.ball[c["ball"]]["e"], mu=b.mu * t.ball[c["ball"]]["mu"], cd=b.cd * c["cd"])
        cam = CameraSpec(latency=t.world.camera.latency, noise_px=t.world.camera.noise_px, noise_d_px=t.world.camera.noise_d_px)
        m, _ = run(frontier.release(c), c["ball"], truth, cam, spec=CatchSpec(), seed=c["seed"], duration=frontier.DURATION, hidden=hidden_for(t.world, ap))
        lost = bool(m["lost"])
    except (ValueError, RuntimeError):
        lost = True
    return {"arm": arm, "ball": c["ball"], "h": c["h"], "r": c["r"], "lost": lost}


def rally_job(a) -> dict:
    from balance.ball import BALLS
    from balance.wall import Wall
    from rally import bench
    from rally.orbit import Setup
    from rally.trial import run

    from .sessions import hidden_for
    arm, tj, cp, seed, cap = a
    if arm == "ref":
        r = bench.job((seed, {}, {}, cap, (bench.D, bench.H, bench.AZ), "tick", True, True, {}, 0.0, False))[0]  # one serve, no session
        return {"arm": arm, "seed": seed, "hits": r["hits"], "end": r["end"]}
    t, ap = _arm(tj, cp)
    nom = Wall(distance=bench.D, azimuth=bench.AZ)
    wall = nom if ap is None or ap.wall is None else ap.wall_of(nom)
    b = BALLS["tennis"]
    truth = replace(b, restitution=b.restitution * t.ball["tennis"]["e"], mu=b.mu * t.ball["tennis"]["mu"])
    real = replace(nom, distance=t.wall["distance"], azimuth=t.wall["azimuth"], e=t.wall["e"], mu=t.wall["mu"])
    serve = tuple(np.random.default_rng([seed, 31]).normal(0.0, 15.0, 2))
    try:
        m, _ = run(Setup(wall, bench.H), truth=truth, wall=real, camera=t.world.camera, seed=seed, serve_xy=serve, max_hits=cap, hidden=hidden_for(t.world, ap))
    except (ValueError, RuntimeError) as e:
        return {"arm": arm, "seed": seed, "hits": 0, "end": f"error: {e}"}
    return {"arm": arm, "seed": seed, "hits": m["hits"], "end": m["end"]}


def wilson(k: int, n: int, z: float = 1.96) -> tuple[float, float]:
    p = k / n
    d = 1 + z * z / n
    c = (p + z * z / (2 * n)) / d
    h = z * np.sqrt(p * (1 - p) / n + z * z / (4 * n * n)) / d
    return float(c - h), float(c + h)


def sessions(d: Path, truth, a, pool) -> dict:
    from catching import frontier
    cal_path = str(d / "calibration.json")
    tj = truth.to_json()
    arms = {"ref": None, "uncal": None, "cal": cal_path}
    seeds = range(a.balance_seeds)
    bal = list(pool.map(balance_job, [(k, tj, None if k != "cal" else cal_path, s) for k in arms for s in seeds]))
    pts = frontier.jobs(POINTS["balls"], POINTS["h"], POINTS["r"], POINTS["phi"], a.catch_n, a.seed)
    cat = list(pool.map(catch_job, [(k, tj, v, c) for k, v in arms.items() for c in pts]))
    ral = list(pool.map(rally_job, [(k, tj, v, 300 + s, a.max_hits) for k, v in arms.items() for s in range(a.rally_seeds)]))
    out = {"balance": {}, "catch": {}, "rally": {}}
    for k in arms:
        b = [x for x in bal if x["arm"] == k]
        out["balance"][k] = {"settle_s": float(np.mean([x["settle"] for x in b])), "final_mm_max": max(x["final_mm"] for x in b),
                             "max_r_mm": max(x["max_r"] for x in b), "peak_tilt_deg": max(x["peak_tilt"] for x in b), "n": len(b)}
        c = [x for x in cat if x["arm"] == k]
        n, kept = len(c), sum(not x["lost"] for x in c)
        out["catch"][k] = {"caught": kept, "n": n, "share": kept / n, "ci95": wilson(kept, n)}
        r = [x for x in ral if x["arm"] == k]
        out["rally"][k] = {"hits": [x["hits"] for x in r], "ends": [x["end"] for x in r]}
    out["raw"] = {"balance": bal, "catch": cat, "rally": ral}
    return out


def verdict(s: dict, a) -> dict:
    b, c, r = s["balance"]["cal"], s["catch"], s["rally"]["cal"]
    return {"balance holds (final r under %.0f mm, every seed)" % BALANCE_MM: b["final_mm_max"] < BALANCE_MM,
            "catch within %.0f points of the ref arm" % CATCH_PTS: c["cal"]["share"] >= c["ref"]["share"] - CATCH_PTS / 100,
            "catch no worse than the uncalibrated host (n = 60: one trial is not a difference)": c["cal"]["share"] >= c["uncal"]["share"],
            f"rally >= {RALLY_HITS} hits on every seed (cap {a.max_hits})": min(r["hits"]) >= min(RALLY_HITS, a.max_hits)}


def main() -> int:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n\n")[0])
    ap.add_argument("--dir", type=Path, default=Path("design/out/bringup/dry"))
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--case", default="mix")
    ap.add_argument("--reuse", action="store_true", help="the steps are done already in --dir: only compare and run the sessions")
    ap.add_argument("--balance-seeds", type=int, default=6)
    ap.add_argument("--catch-n", type=int, default=4, help="draws per frontier point (balls x h x r x phi)")
    ap.add_argument("--rally-seeds", type=int, default=4)
    ap.add_argument("--max-hits", type=int, default=60)
    a = ap.parse_args()
    if not a.reuse:
        code = bringup.main(["all", "--sim", "--dir", str(a.dir), "--seed", str(a.seed), "--case", a.case])
        if code != 0:
            print(f"dry run: a step stopped with status {code}")
            return code
    from .truth import Truth
    cal, truth = CalFile(a.dir / "calibration.json", "sim"), Truth.load(a.dir / "truth.json")
    rec = recovered(cal, truth)
    print("\n== recovered vs the hidden truth")
    for k, v in rec.items():
        print(f"  {k}: {v if isinstance(v, (bool, dict, str)) else np.round(v, 4).tolist()}")
    with ProcessPoolExecutor(int(os.environ.get("SP2_WORKERS", 4)), mp_context=mp.get_context("spawn")) as pool:
        s = sessions(a.dir, truth, a, pool)
    print("\n== sessions on the hidden machine (ref: the sim as the benches draw it; uncal: this machine, nominal host; cal: this machine, calibrated host)")
    for mode in ("balance", "catch", "rally"):
        for k, v in s[mode].items():
            print(f"  {mode:8s} {k:6s} {v}")
    v = verdict(s, a)
    print("\n== criteria")
    for k, ok in v.items():
        print(f"  [{'ok' if ok else 'FAIL'}] {k}")
    (a.dir / "dryrun.json").write_text(json.dumps({"recovered": rec, "sessions": s, "verdict": v}, default=float, indent=1))
    return 0 if all(v.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
