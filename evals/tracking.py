"""Trajectory following: the balancer on a moving reference, with and without its feedforward (control/balancer.py set_reference).

Each trial draws (evals/montecarlo.py's ranges for the ball, the camera and the level error; the path below):
- the path: shape (circle or figure8), radius R (mm, uniform in RADIUS), period T (s, uniform in PERIOD), the ball starting at rest on the centre;
- both modes on the same draw, paired:
  before: the fixed-target law chasing the moving point (feedforward False: the same error, no ṙ, r̈, r⃛);
  after:  the path's ṙ, r̈ in the law's chain and its jerk r⃛ added to w (feedforward True).
Judged over the two periods after the ramp by track_rms (root mean square of |p − r(τ)|, mm) and track_max (mm), evals/scenarios.py tracking.
A path the plate cannot follow (control/reference.py Infeasible: |r̈| over a_cap, |r⃛| over w_cap, |r⁗| over the crank's dw, or the reach) is
recorded `refused`, not flown; the same draw is refused in both modes.

    uv run python -m evals.tracking [-n 200] [--seed 0] [-j N] [--ctl k=v,…] [--kf k=v,…] [-o DIR]  (default: core/paths.out_dir("balance"))
"""

from __future__ import annotations

import argparse
import json
from dataclasses import replace
from pathlib import Path as FsPath

import numpy as np

from core import paths, procpool
from space.cores import count, workers

from control.balancer import ControlSpec, overrides
from control.estimator import KFSpec
from control.reference import SHAPES, Infeasible
from evals.montecarlo import LEVEL
from evals.perturb import Perturb, parse
from evals.scenarios import run, track
from host.machine.machine import EnableHeld
from hw.camera import CameraSpec

RADIUS = (20.0, 60.0)  # mm: the path's full size (the reach is 105 mm: control/reference.py check holds it)
PERIOD = (2.0, 4.0)  # s: one turn
MODES = (("before", False), ("after", True))
_laws: dict = {"control": ControlSpec(), "kf": KFSpec(), "perturb": Perturb()}  # the workers' law, set by _init


def draw(rng: np.random.Generator) -> tuple[dict, str, CameraSpec]:
    """One trial's path, ball, camera and hidden level error (the ranges of evals/montecarlo.py, paired by seed)."""
    case = {
        "shape": SHAPES[rng.integers(len(SHAPES))],
        "radius": round(float(rng.uniform(*RADIUS)), 2),
        "period": round(float(rng.uniform(*PERIOD)), 3),
        "level": rng.uniform(-LEVEL, LEVEL, 2).round(3).tolist(),
    }
    ball = ("golf", "pingpong")[rng.integers(2)]
    cam = CameraSpec(latency=float(rng.uniform(10.0, 40.0)) / 1000, noise_px=float(rng.uniform(0.2, 1.0)))
    return case, ball, cam


def _init(ctl: str, kf: str, perturb: str = "") -> None:
    _laws["perturb"] = parse(perturb)
    _laws["control"] = replace(ControlSpec(), **overrides(ctl))
    _laws["kf"] = replace(KFSpec(), **overrides(kf))


def trial(args) -> dict:
    i, case, ball, cam = args
    out: dict = {"i": i, **case, "ball": ball, "latency": cam.latency, "noise_px": cam.noise_px}
    for mode, ff in MODES:
        try:
            m, _ = run(
                {**track(case["shape"], case["radius"], case["period"], ff), "level": case["level"]},
                ball,
                camera=cam,
                kf=_laws["kf"],
                control=_laws["control"],
                seed=i,
                perturb=_laws["perturb"],
            )
            out[mode] = {**m, "refused": None}
        except Infeasible as e:  # (the path, not the trial: the same for both modes)
            out[mode] = {"refused": f"infeasible: {e}"}
        except EnableHeld as e:  # (the boot's Enable, held: the trial's outcome, as evals/montecarlo.py)
            out[mode] = {"refused": str(e)}
    return out


def _stats(x) -> dict:
    x = np.asarray(x, float)
    if not len(x):
        return {"n": 0, "median": None, "p90": None, "mean": None}
    return {"n": len(x), "median": float(np.median(x)), "p90": float(np.percentile(x, 90)), "mean": float(x.mean())}


def _flown(t: dict, mode: str) -> bool:
    return t[mode].get("refused") is None


def _summary(ts: list[dict]) -> dict:
    """One shape's (or all) numbers per mode, and the paired difference after − before over the trials both modes flew."""
    s: dict = {}
    for mode, _ in MODES:
        flown = [t[mode] for t in ts if _flown(t, mode)]
        s[mode] = {
            **_stats([m["track_rms"] for m in flown]),
            "refused": sum(not _flown(t, mode) for t in ts),
            "lost": sum(bool(m.get("lost")) for m in flown),
            "track_max_median": _stats([m["track_max"] for m in flown])["median"],
        }
    both = [t for t in ts if _flown(t, "before") and _flown(t, "after")]
    s["paired_after_minus_before"] = _stats([t["after"]["track_rms"] - t["before"]["track_rms"] for t in both])
    return s


def result(n: int, seed: int, ctl: str, kf: str, trials: list[dict]) -> dict:
    """Per mode and per shape: track_rms (mm) over the trials flown, the paired difference after − before, and the refusals."""
    summary = {
        shape: _summary([t for t in trials if shape == "all" or t["shape"] == shape]) for shape in ("all", *SHAPES)
    }
    return {"n": n, "seed": seed, "ctl": ctl, "kf": kf, "trials": trials, "summary": summary}


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("-n", type=int, default=200)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("-j", "--workers", dest="j", type=count, default=None, help="worker processes")
    ap.add_argument("--ctl", default="", help="ControlSpec overrides, k=v,k=v")
    ap.add_argument("--kf", default="", help="KFSpec overrides, k=v,k=v")
    ap.add_argument("--perturb", default="", help="the truth off the host's nominal, k=v,k=v (evals/perturb.py)")
    ap.add_argument("-o", "--out", type=FsPath, default=paths.out_dir("balance"))
    args = ap.parse_args()
    args.out.mkdir(parents=True, exist_ok=True)
    rng = np.random.default_rng(args.seed)
    jobs = [(i, *draw(rng)) for i in range(args.n)]
    with procpool.pool(args.j or workers(), initializer=_init, initargs=(args.ctl, args.kf, args.perturb)) as ex:
        trials = list(ex.map(trial, jobs))
    res = result(args.n, args.seed, args.ctl, args.kf, trials)
    (args.out / "tracking.json").write_text(json.dumps(res))
    for shape in ("all", *SHAPES):
        s = res["summary"][shape]
        b, a, d = s["before"], s["after"], s["paired_after_minus_before"]
        print(
            f"{shape:8} before {b['n']:4} flown  track_rms median {b['median'] or 0:6.2f} p90 {b['p90'] or 0:6.2f} mm   "
            f"after {a['n']:4} flown  median {a['median'] or 0:6.2f} p90 {a['p90'] or 0:6.2f} mm   "
            f"paired after−before median {d['median'] or 0:+6.2f} mm  refused {b['refused']}/{a['refused']}"
        )
    print(f"-> {args.out / 'tracking.json'}")


if __name__ == "__main__":
    main()
