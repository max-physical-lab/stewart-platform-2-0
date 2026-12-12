"""The step test on the simulated machine: the ball told point after point (host/client/trials.py disturbance), each held `--every` s, scored by the
one step score (host/base/tracking.py step_score) a real trial's tape is scored by (bench/ballrun.py), over `--seeds` sensor noises.

    uv run python -m evals.steps [--ctl e=3,u=200] [--ball golf] [--n 12] [--every 3] [--seeds 3]
"""

from __future__ import annotations

import argparse
import json
from dataclasses import replace

import numpy as np

from control.balancer import ControlSpec, overrides
from host.base.tracking import step_score
from host.client.trials import disturbance
from hw.ball import BALLS

from evals.scenarios import run

START = 1.0  # s of the ball held at the centre before the first point


def steps(control: ControlSpec, ball: str, n: int, every: float, seed: int) -> dict:
    case = {"kind": "steps", "at": START, "every": every, "to": [disturbance(i) for i in range(n)], "duration": START + n * every}
    m, log = run(case, ball, control=control, seed=seed)
    marks = [(0.0, *control.target), *((START + i * every, x, y) for i, (x, y) in enumerate(case["to"]))]
    return {**step_score(log["t"], log["pos"], marks), "crank_a_peak": m["crank_a_peak"], "peak_tilt": m["peak_tilt"], "lost": m["lost"]}


def pooled(docs: list[dict]) -> dict:
    """The seeds' steps as one set: how many settled, the median and p90 settle time, the worst overshoot and final error."""
    each = [e for d in docs for e in d["each"]]
    done = [e["settle_s"] for e in each if e["settle_s"] is not None]
    col = lambda k: np.array([e[k] for e in each])
    return {
        "n": len(each),
        "settled": len(done),
        "settle_s": {"median": round(float(np.median(done)), 3), "p90": round(float(np.percentile(done, 90)), 3), "max": max(done)} if done else None,
        "overshoot_mm": {"median": round(float(np.median(col("overshoot_mm"))), 1), "max": float(col("overshoot_mm").max())},
        "final_mm": {"median": round(float(np.median(col("final_mm"))), 2), "max": float(col("final_mm").max())},
        "exits": int(col("exits").sum()),
        "crank_a_peak": round(max(d["crank_a_peak"] for d in docs), 1),
        "peak_tilt": round(max(d["peak_tilt"] for d in docs), 2),
        "lost": sum(d["lost"] for d in docs),
    }


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("--ctl", default="", help="ControlSpec overrides, k=v,k=v (control/balancer.py)")
    ap.add_argument("--ball", default="golf", choices=list(BALLS))
    ap.add_argument("--n", type=int, default=12)
    ap.add_argument("--every", type=float, default=3.0)
    ap.add_argument("--seeds", type=int, default=3)
    a = ap.parse_args()
    control = replace(ControlSpec(), **overrides(a.ctl))
    docs = [steps(control, a.ball, a.n, a.every, seed) for seed in range(a.seeds)]
    print(json.dumps({"ctl": a.ctl, "ball": a.ball, **pooled(docs)}))


if __name__ == "__main__":
    main()
