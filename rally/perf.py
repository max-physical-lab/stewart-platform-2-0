"""The wall rally's speed and its plans' timing (stage 3): `SP2_LOCAL=1 sh tools/rtf.sh uv run python -m rally.perf
[--planner proc|model|tick] [--hits 30] [--plan-delay s]`.

One rally (rally/trial.py, the stage-1 setup, a nominal machine) with its planning where the live host has it:
off the tick thread (catching/offtick.py: "proc" waits for the worker, bit for bit the tick's; "model" applies a plan
after its wall-clock round trip and drops it `late` past plan_delay — the live host's timing). Reported:
- rt: simulated s per CPU s of this process (time.process_time: the session's own work, the planner's worker left
  out, as host/perfmodes.py) and per wall s;
- the tick thread's cost per tick (step_us p99/max, the frames' share with it, the worker's wait not: the host's
  tick is 1.25 ms);
- the plans' wall time in the worker (plan_ms p50/p99/max) against the budget plan_delay; in "model" the plans
  dropped (late, busy, stale) and whether the rally held: each strike's plan is the reseeded early one refined, so
  a late refinement leaves the last one in force.
The machine's setup (the session's build, the filter's warm-up) is outside the timed window.
"""

from __future__ import annotations

import argparse
import json
import time
from dataclasses import replace

import numpy as np

from balance.wall import Wall
from host.rallier import RSPEC

from .bench import AZ, D, H
from .orbit import Setup
from .trial import PER_HIT, _run, setup


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--planner", default="proc")
    ap.add_argument("--hits", type=int, default=30)
    ap.add_argument("--plan-delay", type=float, default=None)
    ap.add_argument("--seed", type=int, default=1)
    ap.add_argument("--hold", type=float, default=0.0, help="s the serve's ball is held still before it is let go")
    ap.add_argument("--spec", action="append", default=[], metavar="KEY=VALUE", help="a RallySpec field (float)")
    a = ap.parse_args()
    spec = replace(RSPEC, **{k: float(v) for k, v in (s.split("=", 1) for s in a.spec)})
    spec = spec if a.plan_delay is None else replace(spec, plan_delay=a.plan_delay)
    s = Setup(Wall(distance=D, azimuth=AZ), H)
    p, runner, rally = setup(s, spec=spec, seed=a.seed, planner=a.planner)
    w0, c0 = time.perf_counter(), time.process_time()
    m, _ = _run(p, runner, rally, s, s.wall, (0.0, 0.0), a.hits, 30.0 + PER_HIT * a.hits, False, hold=a.hold)
    wall, cpu = time.perf_counter() - w0, time.process_time() - c0
    keep = ("hits", "end", "t", "plans", "failed", "dribbles", "plan_ms", "planner", "step_us_p99", "step_us_max",
            "late", "stale", "busy", "plans_lost", "rtt_ms_max")
    out = {k: m.get(k) for k in keep}
    out.update(rt_cpu=m["t"] / cpu, rt_wall=m["t"] / wall, cpu_s=cpu, wall_s=wall, plan_delay_ms=1e3 * spec.plan_delay,
               next_rms=float(np.sqrt(np.mean([np.hypot(*x["next"]) ** 2 for x in m["per_hit"] if x.get("next")]))))
    print(json.dumps(out, default=float, indent=1))


if __name__ == "__main__":
    main()
