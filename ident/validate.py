"""Sim-vs-real validation, one command (docs/bringup.md §6).

    uv run python -m ident.validate --real DIR [--out DIR]   # the real machine's dossier (ident/dossier.py)
    uv run python -m ident.validate --selftest [--out DIR]   # a simulated machine with a hidden truth stands in for it

From the machine's dossier: the steps' estimates (servo → kp, kv, td, J0; latency) refit the simulated machine; the sim, run
through the same scripts and Balance cases (ident/record.py), is compared with the dossier's metrics (ident/suite.py
`compare`, tolerances `suite.TOL`). Exit status 1 if any metric is outside its tolerance; the report names the step each
failing metric points at. Heavy (a plant a log): `sh tools/lane.sh 8 uv run python -m ident.validate --selftest`.
"""

from __future__ import annotations

import argparse
import json
import multiprocessing as mp
import os
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from . import latency, servo, suite, tap
from .dossier import BALANCE, SCRIPTS, Dossier
from .marker import MARKS

POINTS_AT = {"crank_rms_deg": "§3 servo (kp, kv, td, J0)", "crank_max_deg": "§3 servo", "speed_peak": "§3 servo (ceilings, J0)",
             "plate_rms_mm": "§2 level / §4 camera", "plate_rms_deg": "§2 level / §4 camera",
             "settle": "§3 servo, §4 latency", "max_r": "§4 latency, §5 ball", "final_rms": "§2 level, §4 camera noise",
             "peak_tilt": "§2 level, §3 servo", "hop": "§5 ball",
             "f_hz": "§3 servo (kp·kv, J0)", "sigma": "§3 servo (kv, J0)",
             "misfit": "the tap (off the centre, or a second mode): redo it"}


def _env():
    from balance.camera import Camera
    from balance.kin import CrankIK
    from balance.params import drive
    from balance.servo import load
    rig = json.loads(Path("web/assets/rig.json").read_text())
    j0 = load()[1]["j0"]
    return rig, CrankIK(rig), Camera(rig), drive(rig, j0)["ratio"], j0


def analyse(d: Dossier) -> dict:
    """The machine's steps 3–4 from its dossier: the fitted drive, J0, the camera latency."""
    rig, ik, cam, ratio, j0n = _env()
    run = d.run("servo")
    f = servo.fit(run, ratio)
    jr = servo.effective(rig, run)
    j0 = f.j0(j0n, jr)
    local = np.column_stack([MARKS, np.full(len(MARKS), cam.plate_top)])
    lat = latency.estimate(d.run("latency"), ik, cam, local)
    return {"kp": f.kp, "kv": f.kv * (j0 + jr) / j0, "td": float(f.td.mean()), "j0": float(j0), "j0_nominal": j0n,
            "tau": lat["tau"], "rms_motor_rad": float(f.rms.mean())}


def measure(d: Dossier, td: float, tau: float) -> dict[str, dict]:
    """{case: metrics} of a dossier, td and tau as the machine's own fit gave them (the same for both sides)."""
    _, _, cam, ratio, _ = _env()
    local = np.column_stack([MARKS, np.full(len(MARKS), cam.plate_top)])
    out = {}
    for n in SCRIPTS:
        pose_of_t, _ = suite.scripted(n)
        out[f"script:{n}"] = suite.script_metrics(d.run(f"script_{n}"), local, cam, pose_of_t, ratio, td, tau)
    for n in BALANCE:
        out[f"balance:{n}"] = suite.balance_metrics(d.balance(n))
    ring = tap.ring(d.run("tap"))
    out["tap"] = {k: ring[k] for k in ("f_hz", "sigma", "misfit")}
    return out


def report(sim: dict, real: dict) -> tuple[dict, bool]:
    rep = {c: suite.compare(sim[c], real[c]) for c in real}
    return rep, all(v["ok"] for r in rep.values() for v in r.values())


def show(rep: dict) -> str:
    rows = ["%-16s %-14s %10s %10s %9s  %s" % ("case", "metric", "sim", "real", "tol", "")]
    for case, r in rep.items():
        for m, v in sorted(r.items()):
            rows.append("%-16s %-14s %10.3f %10.3f %9.3f  %s" % (case, m, v["sim"], v["real"], v["tol"],
                        "ok" if v["ok"] else "FAIL → " + POINTS_AT.get(m, "?")))
    return "\n".join(rows)


# the stand-ins for the real machine, as scales on the fitted drive: kp, kv, extra td (s), J0
CASES = {"mix": (0.85, 1.0, 0.7e-3, 1.3), "kp1.25": (1.25, 1.0, 0.0, 1.0), "kv0.8": (1.0, 0.8, 0.0, 1.0),
         "j0x1.6": (1.0, 1.0, 0.0, 1.6), "j0x0.7": (1.0, 1.0, 0.0, 0.7), "slow": (0.7, 0.7, 2.0e-3, 1.5)}


def hidden(case: str = "mix", seed: int = 0):
    """The stand-in for the real machine: a zero error, a drive off the fitted one, a late camera."""
    from balance.sensor import CameraSpec
    from balance.servo import load

    from .sim import World
    p, fixed = load()
    kp, kv, td, j0 = CASES[case]
    rng = np.random.default_rng(100 + seed)
    return World(zero=rng.normal(0, 0.02, 6), seed=seed, camera=CameraSpec(latency=0.025),
                 servo={"kp": p["kp"] * kp, "kv": p["kv"] * kv, "td": p["td"] + td}, j0=fixed["j0"] * j0)


def refit_world(a: dict, perturb: dict | None = None):
    """The simulated machine the estimates describe: no zero error (the host trims it away), the fitted drive.
    `perturb`: scales on kp, kv, j0 (td: seconds added) off the fit, to see which metric each one moves."""
    from balance.sensor import CameraSpec

    from .sim import World
    k = {"kp": 1.0, "kv": 1.0, "j0": 1.0, "td": 0.0, **(perturb or {})}
    return World(servo={"kp": a["kp"] * k["kp"], "kv": a["kv"] * k["kv"], "td": a["td"] + k["td"]}, j0=a["j0"] * k["j0"],
                 camera=CameraSpec(latency=a["tau"]), seed=1)


TUNE_LIMIT = 0.25  # the tap may ask the §3 fit for at most this much change in kp or kv (a factor 1.25 either way)


def tune_to_tap(est: dict, ring_real: dict, pool, scale: dict, iters: int = 2) -> tuple[dict, dict]:
    """The tap is the authority on the drive's stiffness and damping against a hammer (docs/bringup.md §6): f ∝ √(kp·kv_eff),
    σ = kv_eff/2, so the sim's kv is scaled by σ_real/σ_sim and its kp by (f_real/f_sim)²·σ_sim/σ_real, from sim taps of
    the world so far (Newton in the logs, `iters` times). -> (scale, {the tap's ask: kp, kv, after: the sim's f, σ})."""
    from .record import job
    scale = {"kp": 1.0, "kv": 1.0, "j0": 1.0, "td": 0.0, **scale}
    ask = {"kp": 1.0, "kv": 1.0}
    for _ in range(iters + 1):
        sim = tap.ring(job(("tap", "tap", refit_world(est, scale), None)))
        if _ == iters:
            break
        a, b = ring_real["sigma"] / sim["sigma"], (ring_real["f_hz"] / sim["f_hz"]) ** 2
        scale["kv"] *= a
        scale["kp"] *= b / a
        ask["kv"] *= a
        ask["kp"] *= b / a
    return scale, {**ask, "f_hz": sim["f_hz"], "sigma": sim["sigma"], "ok": all(abs(np.log(v)) <= np.log(1 + TUNE_LIMIT) for v in ask.values())}


def main() -> None:
    from .record import record
    ap = argparse.ArgumentParser()
    g = ap.add_mutually_exclusive_group(required=True)
    g.add_argument("--real", type=Path)
    g.add_argument("--selftest", action="store_true")
    ap.add_argument("--case", choices=list(CASES), default="mix", help="--selftest: which hidden drive")
    ap.add_argument("--perturb", nargs="*", default=[], metavar="kp=1.4", help="scale the refit drive (td=+0.001: seconds)")
    ap.add_argument("--reuse", action="store_true", help="--selftest: keep the machine's dossier already in --out")
    ap.add_argument("--out", type=Path, default=Path("design/out/validate"))
    a = ap.parse_args()
    ik = _env()[1]
    with ProcessPoolExecutor(int(os.environ.get("SP2_WORKERS", 4)), mp_context=mp.get_context("spawn")) as pool:
        kept = a.reuse and (a.out / "machine" / "servo.npz").exists()
        real = Dossier(a.real) if a.real else Dossier(a.out / "machine") if kept else record(hidden(a.case), a.out / "machine", pool, ik)
        est = analyse(real)
        print("estimates:", json.dumps({k: round(v, 6) for k, v in est.items()}))
        scale, ask = tune_to_tap(est, tap.ring(real.run("tap")), pool, {k: float(v) for k, v in (x.split("=") for x in a.perturb)})
        print("tap asks of the fit: kp x%.3f, kv x%.3f (%s); the sim then rings at %.2f Hz, sigma %.0f/s" % (
            ask["kp"], ask["kv"], "within ±%d %%" % (TUNE_LIMIT * 100) if ask["ok"] else "TOO MUCH: the fit and the tap disagree", ask["f_hz"], ask["sigma"]))
        sim = record(refit_world(est, scale), a.out / "sim", pool, ik, calibrated=False)
    rep, ok = report(measure(sim, est["td"], est["tau"]), measure(real, est["td"], est["tau"]))
    ok = ok and ask["ok"]
    (a.out / "report.json").write_text(json.dumps({"estimates": est, "tap_ask": ask, "compare": rep, "ok": ok}, default=float, indent=1))
    print(show(rep))
    print("PASS" if ok else "FAIL")
    raise SystemExit(0 if ok else 1)


if __name__ == "__main__":
    main()
