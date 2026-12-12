"""#617: how long the balancer takes to settle a disturbed ball, and what the cranks pay, against its weights (simulation).

    PYTHONPATH=. uv run python bench/results/2026-12-12-flick617/sweep.py VARIANT

evals.scenarios' flick, offset and push with both balls, seeds 1..8, 4 s each. One JSON line per trial, then one summary per case and ball.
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
    "w20": {"omega": 20.0},
    "w25s90": {"omega": 25.0, "slew": 90.0},
}


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    ap.add_argument("variant", choices=list(VARIANTS))
    name = ap.parse_args().variant
    spec = ControlSpec(**VARIANTS[name])
    summaries = []
    for case in ("flick", "offset", "push"):
        for ball in ("golf", "pingpong"):
            trials = []
            for seed in range(1, 9):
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
                    "rms_med": round(float(np.median([m["final_rms"] for m in trials])), 2),
                }
            )
    for row in summaries:
        print(json.dumps(row))


if __name__ == "__main__":
    main()
