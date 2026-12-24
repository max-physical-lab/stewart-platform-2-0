"""Swap the ball, calibrate nothing: the balancer on unknown balls, on the simulated machine.

The host believes one ball of the catalog (`--ball`, the bench's by default); the plate carries another, drawn per trial from hw/ballsample.py
(breakaway from the REAL plate, size and mass from the catalog). Every ball gets the step test of evals/steps.py (told point after point,
host/client/trials.py disturbance), under a hidden level error and camera draws in evals/montecarlo.py's ranges, scored as a REAL tape is
(host/base/tracking.py rail_score, step_score). A ball passes when it never comes to the plate's rail and every step ends within the score's
tolerance. `--truth tennis` puts one known ball under the same draws: the baseline the unknown balls are read against. With `--every 0.6` each point
is told while the ball still moves to the one before: no step settles, and `rail` is what the run is read by.

    uv run python -m evals.randomballs [-n 40] [--seed 0] [-j N] [--truth SPEC] [--steps 6] [--every 4] [--ctl k=v,…] [--kf k=v,…] [-o DIR]
"""

from __future__ import annotations

import argparse
import json
import math
from dataclasses import replace
from pathlib import Path

import numpy as np

from bench.card.provenance import provenance
from bench.card.trial import from_log
from control.balancer import ControlSpec, overrides
from control.estimator import KFSpec
from core import paths, procpool
from core.rig import rig_of
from evals.montecarlo import LATENCY_MS, LEVEL, NOISE_PX
from evals.scenarios import run
from host.base.tracking import rail_score, rail_totals, step_score, step_totals
from host.client.trials import disturbance
from hw.ball import BALLS, BENCH, Ball
from hw.ballsample import resolve
from hw.camera import CameraSpec
from space.cores import count, workers

START = 1.0  # s of the ball held at the centre before the first point (evals/steps.py)


def draw(seed: int) -> tuple[list[float], CameraSpec]:
    """The trial's hidden level error (deg) and camera, from its seed alone (a shard or a rerun draws the same)."""
    rng = np.random.default_rng([seed, 1])
    level = rng.uniform(-LEVEL, LEVEL, 2).round(3).tolist()
    return level, CameraSpec(latency=float(rng.uniform(*LATENCY_MS)) / 1000, noise_px=float(rng.uniform(*NOISE_PX)))


def describe(b: Ball) -> dict:
    """The ball's numbers a failure is read against."""
    return {
        "radius_mm": round(b.radius_mm, 1),
        "mass_g": round(b.mass * 1e3, 1),
        "k": round(b.k, 3),
        "breakaway_deg": round(math.degrees(math.atan(b.breakaway / b.radius)), 2),
        "mu": round(b.mu, 2),
    }


def trial(job: tuple) -> dict:
    seed, spec, ball, n, every, ctl, kf, prov = job
    truth = resolve(spec)
    level, camera = draw(seed)
    control = replace(ControlSpec(), **overrides(ctl))
    case = {
        "kind": "steps",
        "at": START,
        "every": every,
        "to": [disturbance(i) for i in range(n)],
        "duration": START + n * every,
        "level": level,
    }
    m, log = run(
        case, ball, camera=camera, kf=replace(KFSpec(), **overrides(kf)), control=control, seed=seed, truth=truth
    )
    marks = [(0.0, *control.target), *((START + i * every, x, y) for i, (x, y) in enumerate(case["to"]))]
    score = step_score(log["t"], log["pos"], marks)
    rail = rail_score(log["t"], log["pos"])
    passed = not m["lost"] and not rail["contacts"] and score["n"] > 0 and score["settled"] == score["n"]
    named = describe(truth)
    meta = {
        "source": "sim",
        "variant": ", ".join(x for x in (ctl, kf) if x) or "default",
        "seed": seed,
        "ball": named,
        "group": "rand" if spec.startswith("rand") else spec,
        "swap": spec.startswith(
            "rand"
        ),  # a random ball is a new ball to a controller that starts every trial knowing none
        **prov,
    }
    raw = from_log(
        log,
        marks[1:],
        goal0=control.target,
        cap_deg=log["cone"],
        edge_mm=float(rig_of()["platform"]["radius"]),
        meta=meta,
    )
    return {
        "seed": seed,
        "spec": spec,
        "ball": named,
        "level": level,
        "latency": camera.latency,
        "noise_px": camera.noise_px,
        "passed": passed,
        "lost": bool(m["lost"]),
        "rail": rail,
        "peak_tilt": m["peak_tilt"],
        "crank_a_peak": m["crank_a_peak"],
        "score": score,
        "trial": raw.to_dict(),  # (the raw record, bench/card's Trial: `python -m bench.card report` scores it, on any axis it has now or later)
    }


def summary(trials: list[dict]) -> dict:
    """The pooled steps of every ball, and the balls that did not pass."""
    each = [e for t in trials for e in t["score"]["each"]]
    finals = [e["final_mm"] for e in each]
    overs = [e["overshoot_mm"] for e in each]
    return {
        "balls": len(trials),
        "passed": sum(t["passed"] for t in trials),
        "lost": sum(t["lost"] for t in trials),
        "rail": rail_totals([t["rail"] for t in trials]),
        "steps": len(each),
        **step_totals(each),
        "final_mm_p90": round(float(np.percentile(finals, 90)), 1) if finals else None,
        "overshoot_mm_p90": round(float(np.percentile(overs, 90)), 1) if overs else None,
        "failed": [
            {
                "seed": t["seed"],
                **t["ball"],
                "settled": f"{t['score']['settled']}/{t['score']['n']}",
                "rail": t["rail"],
                "lost": t["lost"],
            }
            for t in trials
            if not t["passed"]
        ],
    }


def main(argv: list[str] | None = None) -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("-n", type=int, default=40)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("-j", "--workers", dest="j", type=count, default=None, help="worker processes")
    ap.add_argument(
        "--truth",
        default="",
        help="one ball spec (hw/ballsample.py) for every trial; default: rand:<seed>, a different ball each",
    )
    ap.add_argument("--ball", default=BENCH, choices=sorted(BALLS), help="the ball the host believes")
    ap.add_argument("--steps", type=count, default=6)
    ap.add_argument("--every", type=float, default=4.0)
    ap.add_argument("--ctl", default="", help="ControlSpec overrides, k=v,k=v")
    ap.add_argument("--kf", default="", help="KFSpec overrides, k=v,k=v")
    ap.add_argument("-o", "--out", type=Path, default=paths.out_dir("balance"))
    a = ap.parse_args(argv)
    a.out.mkdir(parents=True, exist_ok=True)
    prov = provenance(a.out.name)
    jobs = [
        (s, a.truth or f"rand:{s}", a.ball, a.steps, a.every, a.ctl, a.kf, prov) for s in range(a.seed, a.seed + a.n)
    ]
    with procpool.pool(a.j or workers()) as ex:
        trials = list(ex.map(trial, jobs))
    total = summary(trials)
    opts = {
        "truth": a.truth or "rand",
        "ball": a.ball,
        "steps": a.steps,
        "every": a.every,
        "ctl": a.ctl,
        "kf": a.kf,
        "seed": a.seed,
    }
    (a.out / "randomballs.json").write_text(json.dumps({**opts, "summary": total, "trials": trials}))
    print(json.dumps({k: v for k, v in total.items() if k != "failed"}))
    for f in total["failed"]:
        print("  failed:", json.dumps(f))


if __name__ == "__main__":
    main()
