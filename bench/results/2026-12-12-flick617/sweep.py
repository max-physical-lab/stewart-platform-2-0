"""#617: how long the balancer takes to settle a disturbed ball, and what the cranks pay, against its weights (simulation).

    PYTHONPATH=. uv run python bench/results/2026-12-12-flick617/sweep.py VARIANT [--seeds N]

evals.scenarios' flick, offset and push with both balls, seeds 1..N (8), 4 s each. One JSON line per trial, then one summary per case and ball.
"""

import argparse
import json
from typing import Any

import numpy as np

from control.balancer import ControlSpec
from evals.scenarios import NAMED, run

VARIANTS: dict[str, dict[str, Any]] = {
    "now": {},
    "u150": {"u": 150.0},
    "u250": {"u": 250.0},
    "v150": {"v": 150.0},
    "e2": {"e": 2.0},
    "w20s50": {"omega": 20.0, "slew": 50.0},  # (ω·slew held: 2·ω·slew = 35 rad/s², half of g at the plate's edge)
    "w12s80": {"omega": 12.5, "slew": 80.0},
}


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("variant", choices=list(VARIANTS))
    ap.add_argument("--seeds", type=int, default=8)
    args = ap.parse_args()
    name = args.variant
    spec = ControlSpec(**VARIANTS[name])
    summaries = []
    for case in ("flick", "offset", "push"):
        for ball in ("golf", "pingpong"):
            trials = []
            for seed in range(1, args.seeds + 1):
                m, _ = run(NAMED[case], ball, seed=seed, duration=4.0, control=spec)
                trials.append(m)
                print(json.dumps({"variant": name, "case": case, "ball": ball, "seed": seed, **m}), flush=True)
            s = np.array([m["settle"] for m in trials if m["settle"] is not None and not m["lost"]])
            summaries.append(
                {
                    "summary": name,
                    "case": case,
                    "ball": ball,
                    "n": len(trials),
                    "fail": len(trials) - len(s),
                    "settle_med": round(float(np.median(s)), 3) if len(s) else None,
                    "settle_max": round(float(s.max()), 3) if len(s) else None,
                    "crank_a_peak": round(max(m["crank_a_peak"] for m in trials)),
                    "crank_a_over": sum(m["crank_a_over"] for m in trials),
                    "hop_max": round(max(m["hop"] for m in trials), 2),
                    "rms_med": round(float(np.median([m["final_rms"] for m in trials])), 2),
                }
            )
    for row in summaries:
        print(json.dumps(row))


if __name__ == "__main__":
    main()
