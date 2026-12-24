"""The step test on the simulated machine: the ball told point after point (host/client/trials.py disturbance), first each held `--every` s, then
HURRY s apart, each told while the ball and the plate still move to the one before. Both are scored as a real trial's tape is (bench/ballrun.py), over
`--seeds` sensor noises: by the plate's rail first (host/base/tracking.py rail_score: a contact is a dropped ball), then by the steps (step_score).

    uv run python -m evals.steps [--ctl e=3,u=200] [--ball golf] [--n 12] [--every 3] [--seeds 3]
"""

from __future__ import annotations

import argparse
import json
from dataclasses import replace

from control.balancer import ControlSpec, overrides
from host.base.tracking import rail_score, rail_totals, step_score, step_totals
from host.client.trials import disturbance
from hw.ball import BALLS

from evals.scenarios import TRANSITIONS, run

START = 1.0  # s of the ball held at the centre before the first point
HURRY = TRANSITIONS["hurried"]["every"]


def steps(control: ControlSpec, ball: str, n: int, every: float, seed: int) -> dict:
    case = {
        "kind": "steps",
        "at": START,
        "every": every,
        "to": [disturbance(i) for i in range(n)],
        "duration": START + n * every,
    }
    m, log = run(case, ball, control=control, seed=seed)
    marks = [(0.0, *control.target), *((START + i * every, x, y) for i, (x, y) in enumerate(case["to"]))]
    return {
        "rail": rail_score(log["t"], log["pos"]),
        **step_score(log["t"], log["pos"], marks),
        "crank_a_peak": m["crank_a_peak"],
        "peak_tilt": m["peak_tilt"],
        "lost": m["lost"],
    }


def pooled(docs: list[dict]) -> dict:
    """The seeds' steps as one set (host/base/tracking.py step_totals), with the worst of the seeds' plant numbers."""
    each = [e for d in docs for e in d["each"]]
    return {
        "rail": rail_totals([d["rail"] for d in docs]),
        "n": len(each),
        **step_totals(each),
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
    of = {
        name: pooled([steps(control, a.ball, a.n, every, seed) for seed in range(a.seeds)])
        for name, every in (("held", a.every), ("hurried", HURRY))
    }
    print(json.dumps({"ctl": a.ctl, "ball": a.ball, **of}))


if __name__ == "__main__":
    main()
