"""The oracle's ladder: drops from rest at heights up to 20 m, plate still vs the catch.

Impact speed with drag (catching/drop.py); each drop run as catching/oracle.py
catch() in both modes; plus four traced catches (0.1 and 1 m, both balls).

    uv run python -m catching.ladder [-j N] [-o design/out/catching]   (~70 min of runs; workers: space/cores.py)
"""

from __future__ import annotations

import argparse
import json
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

from balance.ball import BALLS
from space.cores import count, workers

from .drop import impact_speed
from .oracle import catch

LADDER = (0.01, 0.02, 0.04, 0.07, 0.1, 0.2, 0.3, 0.5, 0.7, 1.0, 1.5, 2.0, 3.0, 5.0, 10.0, 20.0)  # m drops
SHOW = ("ball", "mode", "h_m", "v_imp", "touches", "holds", "hop_mm", "land_v_rel", "first_peak_N", "settle",
        "follow_err_deg", "over23_ms", "tripped", "error")


def v_of(h: float, ball: str) -> float:
    return float(1e3 * impact_speed([h], BALLS[ball])[0])


def _run(job) -> dict:
    ball, h, mode = job
    v = v_of(h, ball)
    try:
        row = {"h_m": h, **catch(mode, v, ball)}
    except (ValueError, RuntimeError) as err:
        row = {"h_m": h, "mode": mode, "ball": ball, "v_imp": v, "error": str(err)}
    print(json.dumps({k: row.get(k) for k in SHOW}), flush=True)
    return row


def _trace(job) -> dict:
    ball, h = job
    return catch("catch", v_of(h, ball), ball, trace=True)["trace"]


def sweep(heights_m=LADDER, balls=("golf", "pingpong"), ex=None) -> list[dict]:
    """Every (ball, height, mode) run, in that order; over ex's workers when given."""
    jobs = [(b, h, m) for b in balls for h in heights_m for m in ("still", "catch")]
    return list((ex.map if ex else map)(_run, jobs))


def main() -> None:
    ap = argparse.ArgumentParser(description=(__doc__ or "").split("\n")[0])
    ap.add_argument("-j", "--workers", dest="j", type=count, default=None, help="worker processes (default: space/cores.py)")
    ap.add_argument("-o", "--out", default="design/out/catching")
    a = ap.parse_args()
    out = Path(a.out)
    out.mkdir(parents=True, exist_ok=True)
    shown = [(b, h) for b in ("golf", "pingpong") for h in (0.1, 1.0)]
    with ProcessPoolExecutor(a.j or workers()) as ex:
        traces = dict(zip((f"{b}-{h:g}" for b, h in shown), ex.map(_trace, shown)))
        rows = sweep(ex=ex)
    (out / "oracle_traces.json").write_text(json.dumps(traces))
    (out / "oracle.json").write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
