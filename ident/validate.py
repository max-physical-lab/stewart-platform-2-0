"""Sim-vs-real validation, one command (docs/bringup.md §6).

    uv run python -m ident.validate --real DIR [--out DIR]   # the real machine's dossier (ident/dossier.py)
    uv run python -m ident.validate --selftest [--out DIR]   # a simulated machine with a hidden truth stands in for it

From the machine's dossier: the steps' estimates (servo → kp, kv, td, at the bench's J0; latency) refit the simulated machine; the sim, run
through the same scripts and Balance cases (ident/record.py), is compared with the dossier's metrics (ident/suite.py
`compare`, tolerances `suite.TOL`). Exit status 1 if any metric is outside its tolerance; the report names the step each
failing metric points at. Heavy (a plant a log): `sh tools/lane.sh 8 uv run python -m ident.validate --selftest`.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path

import numpy as np

from core import procpool
from . import latency, servo, suite, tapfit
from .dossier import BALANCE, HOLDOUT, SCRIPTS, Dossier
from core import paths
from core import durable
from core.rig import rig_of
from host.sense.marker import local_of
from space.cores import workers
from host.cal.calstore import CalStore
from hw.params import drive
from hw.servo import load

POINTS_AT = {
    "crank_rms_deg": "§3 servo (kp, kv, td; J0 is the bench's, §3)",
    "crank_max_deg": "§3 servo",
    "speed_peak": "§3 servo (kp, kv)",
    "plate_rms_mm": "§2 level / §4 camera",
    "plate_rms_deg": "§2 level / §4 camera",
    "settle": "§3 servo, §4 latency",
    "max_r": "§4 latency, §5 ball",
    "final_rms": "§2 level, §4 camera noise",
    "peak_tilt": "§2 level, §3 servo",
    "hop": "§5 ball",
    "misfit": "§3 servo (kp, kv, td: the tap off the fit's point; J0 is the bench's), or redo the tap",
}


def _env():
    from hw.camera import Camera  # lazy: defers numba
    from kin.crank import CrankIK  # lazy: defers numba

    rig = rig_of()
    j0 = servo.j0()  # the bench's, not fitted (#1293)
    return rig, CrankIK(rig), Camera(rig), drive(rig, j0)["ratio"], j0


def analyse_servo(d: Dossier) -> dict:
    """Step 3 from its dossier files (servo.npz, tap.npz): the drive's kp, kv and the legs' td by indirect inference on the decoupled
    fit (ident/servo.py `indirect`: the simulated machine at the candidate, refitted the same way), at the bench's J0 (`servo.j0`,
    not fitted: #1293). `td_fit` (and `td_legs`): host tick → the shaft starts; `td`: the drive's own, the plant's (the fit's less
    sim.chain_delay)."""
    rig, _, _, ratio, j0 = _env()
    run = d.run("servo")

    from host.rules import excite as stream  # lazy: defers mujoco/numba
    from .sim import World, chain_delay, stream as sim_stream  # lazy: defers coal/mujoco/numba/scipy

    p, fixed = load()

    def plant(kp, kv, td):
        return sim_stream(
            World(servo={"kp": kp, "kv": kv, "td": td - chain_delay()}, j0=j0, seed=1),
            stream.excite,
            stream.T_MULTI + 0.5,
        )

    res = servo.indirect(run, ratio, rig, plant)
    th, f, hist = res.theta, res.fit, res.hist
    return {
        "kp": float(th[0]),
        "kv": float(th[1]),
        "td": float(th[2]) - chain_delay(),
        "td_fit": float(th[2]),
        "j0": j0,
        "iterations": len(hist),
        "rms_motor_rad": float(f.rms.mean()),
        "td_legs": f.td.tolist(),
        "kp_nominal": p["kp"],
        "kv_nominal": p["kv"],
    }


def analyse_latency(d: Dossier) -> dict:
    """Step 4's latency from latency.npz."""
    _, ik, cam, _, _ = _env()
    local = local_of(cam)
    c = d.cal()  # what the host trimmed by (the dossier's cal JSON)
    return latency.estimate(d.run("latency"), ik, cam, local, trim=None if c is None else c.zero)


def analyse(d: Dossier) -> dict:
    """The machine's steps 3–4 from its dossier: the fitted drive (J0 the bench's), the camera latency."""
    a = analyse_servo(d)
    return {k: a[k] for k in ("kp", "kv", "td", "td_fit", "j0")} | {
        "tau": analyse_latency(d)["tau"],
        "rms_motor_rad": a["rms_motor_rad"],
    }


def measure(d: Dossier, td: float, tau: float, trace: tuple) -> dict[str, dict]:
    """{case: metrics} of a dossier, td (host tick → the shaft starts: the fit's `td_fit`) and tau as the machine's own fit gave them (the same for both sides); `trace`: the
    refit sim's own crank trace of the hold-out tap (sim.tap_trace), what the hold-out tap's reads are matched against."""
    _, _, cam, ratio, _ = _env()
    local = local_of(cam)
    out = {}
    for n in SCRIPTS:
        pose_of_t, _ = suite.scripted(n)
        out[f"script:{n}"] = suite.script_metrics(d.run(f"script_{n}"), local, cam, pose_of_t, ratio, td, tau)
    for n in BALANCE:
        out[f"balance:{n}"] = suite.balance_metrics(d.balance(n))
    # the centre tap is in the servo fit; tap2 (another point and size) is the independent check: its six legs' reads against the
    # refit sim's waveform (residual rms / signal rms; the modes' shares move with the drive, so no one (f, sigma) is compared)
    out["tap2"] = {"misfit": tapfit.mismatch(tapfit.window(d.run("tap2"))[1], trace)[0]}
    return out


def report(sim: dict, real: dict) -> tuple[dict, bool]:
    rep = {c: suite.compare(sim[c], real[c], case=c) for c in real}
    return rep, all(v["ok"] for r in rep.values() for v in r.values())


def show(rep: dict) -> str:
    rows = ["%-16s %-14s %10s %10s %9s  %s" % ("case", "metric", "sim", "real", "tol", "")]
    for case, r in rep.items():
        for m, v in sorted(r.items()):
            rows.append(
                "%-16s %-14s %10.3f %10.3f %9.3f  %s"
                % (case, m, v["sim"], v["real"], v["tol"], "ok" if v["ok"] else "FAIL → " + POINTS_AT.get(m, "?"))
            )
    return "\n".join(rows)


# the stand-ins for the real machine, as scales on the fitted drive: kp, kv, extra td (s), J0
CASES = {
    "mix": (0.85, 1.0, 0.7e-3, 1.3),
    "kp1.25": (1.25, 1.0, 0.0, 1.0),
    "kv0.8": (1.0, 0.8, 0.0, 1.0),
    "j0x1.6": (1.0, 1.0, 0.0, 1.6),
    "j0x0.7": (1.0, 1.0, 0.0, 0.7),
    "slow": (0.7, 0.7, 2.0e-3, 1.5),
}


def hidden(case: str = "mix", seed: int = 0):
    """The stand-in for the real machine: a zero error, a drive off the fitted one, a late camera."""
    from hw.camera import CameraSpec  # lazy: defers numba

    from .sim import World  # lazy: defers coal/mujoco/numba/scipy

    p, fixed = load()
    kp, kv, td, j0 = CASES[case]
    rng = np.random.default_rng(100 + seed)
    return World(
        zero=rng.normal(0, 0.02, 6),
        seed=seed,
        camera=CameraSpec(latency=0.025),
        servo={"kp": p["kp"] * kp, "kv": p["kv"] * kv, "td": p["td"] + td},
        j0=fixed["j0"] * j0,
    )


def refit_world(a: dict, perturb: dict | None = None):
    """The simulated machine the estimates describe: no zero error (the host trims it away), the fitted drive.
    `perturb`: scales on kp, kv, j0 (td: seconds added) off the fit, to see which metric each one moves."""
    from hw.camera import CameraSpec  # lazy: defers numba

    from .sim import World  # lazy: defers coal/mujoco/numba/scipy

    k = {"kp": 1.0, "kv": 1.0, "j0": 1.0, "td": 0.0, **(perturb or {})}
    return World(
        servo={"kp": a["kp"] * k["kp"], "kv": a["kv"] * k["kv"], "td": a["td"] + k["td"]},
        j0=a["j0"] * k["j0"],
        camera=CameraSpec(latency=a["tau"]),
        seed=1,
    )


def main() -> None:
    from .record import record  # lazy: defers coal/cv2/mujoco/numba/scipy

    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--real", type=Path)
    g.add_argument("--selftest", action="store_true")
    ap.add_argument("--case", choices=list(CASES), default="mix", help="--selftest: which hidden drive")
    ap.add_argument(
        "--perturb", nargs="*", default=[], metavar="kp=1.4", help="scale the refit drive (td=+0.001: seconds)"
    )
    ap.add_argument("--reuse", action="store_true", help="--selftest: keep the machine's dossier already in --out")
    ap.add_argument("--out", type=Path, default=paths.out_dir("validate"))
    ap.add_argument(
        "--store",
        type=Path,
        default=None,
        help="the calibration store: the verdict goes into its validate section (calrun.step.run)",
    )
    a = ap.parse_args()
    perturb = {k: float(v) for k, v in (x.split("=") for x in a.perturb)}
    if unknown := sorted(
        set(perturb) - {"kp", "kv", "j0", "td"}
    ):  # (refit_world reads no other: a typo would run unperturbed, #988)
        ap.error(f"--perturb: no such parameter {unknown} (kp, kv, j0, td)")
    ik = _env()[1]
    with procpool.pool(workers()) as pool:
        kept = a.reuse and (a.out / "machine" / "servo.npz").exists()
        real = (
            Dossier(a.real)
            if a.real
            else Dossier(a.out / "machine")
            if kept
            else record(hidden(a.case), a.out / "machine", pool, ik)
        )
        try:
            est = analyse(real)
        except servo.NotConverged as e:  # no estimate, so no verdict: the message names the next step (#1388)
            raise SystemExit(f"validate: {e}") from None
        print("estimates:", json.dumps({k: round(v, 6) for k, v in est.items()}))
        sim = record(refit_world(est, perturb), a.out / "sim", pool, ik, calibrated=False)
    from .sim import tap_trace  # lazy: defers coal/mujoco/numba/scipy

    trace = tap_trace(refit_world(est, perturb), **HOLDOUT)
    rep, ok = report(measure(sim, est["td_fit"], est["tau"], trace), measure(real, est["td_fit"], est["tau"], trace))
    durable.replace_file(
        a.out / "report.json",
        json.dumps({"estimates": est, "compare": rep, "ok": ok}, default=float, indent=1).encode(),
    )
    print(show(rep))
    if (
        a.store is not None
    ):  # the gate's verdict, as the calibration's own section (one writer: the store; actor calrun:validate)
        from datetime import datetime, timezone

        verdict = {
            "ok": bool(ok),
            "compare": json.loads(json.dumps(rep, default=float)),
            "dossier": str(a.real or a.out / "machine"),
            "at": datetime.now(timezone.utc).isoformat(timespec="seconds"),
        }
        CalStore(a.store).update(
            "calrun:validate", f"validate: {'PASS' if ok else 'FAIL'}", lambda d: d.__setitem__("validate", verdict)
        )
    print("PASS" if ok else "FAIL")
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
