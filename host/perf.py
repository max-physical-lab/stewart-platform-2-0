"""The simulator's cost (docs/simulation.md: what an RL loop can skip):
`uv run python -m host.perf [seconds]`. Three numbers, each on the live
machine's configuration (clocked drives over the CAN buses, its clocks drawn
from a fixed seed):
- plant: µs per plant step (balance/plant.py: drives + MuJoCo, no firmware);
- tick: µs per 800 Hz host tick, all in (host + G474 + buses + 12.5 plant
  steps of 0.1 ms; the plant's share is the plant number × 12.5);
- live: simulated s per CPU s of a powered live session (host/live.py:
  host, machine, USB link, camera; the wall-clock pacing left out) holding
  pose 0.
Times are this process's CPU time (time.process_time), not wall time. On a
busy computer both swing: wall time by 2× or more, CPU time by 1.5–4×
(macOS moves the work to slower cores). Compare runs made side by side, on
one computer (best of several), or the shares (host/perfsplit.py).
"""

from __future__ import annotations

import json
import sys
import time

import numpy as np

from balance.plant import ASSETS, Plant

from .host import Host
from .live import Live
from .machine import SimMachine, machine_clocks
from .rate import RATE
from .runner import Runner

SEED = 7


def _plant_us(seconds: float) -> float:
    clocks, _ = machine_clocks(np.random.default_rng(SEED))
    p = Plant("golf", clocks=clocks)
    n = round(seconds / p.m.opt.timestep)
    t0 = time.process_time()
    for _ in range(n):
        p.step()
    return (time.process_time() - t0) / n * 1e6


def _tick_us(seconds: float) -> float:
    clocks, tim = machine_clocks(np.random.default_rng(SEED))
    p = Plant("golf", clocks=clocks)
    run = Runner(Host(p.rig, RATE), SimMachine(p, tim=tim))
    t0 = time.process_time()
    run.advance(p.t + seconds)
    return (time.process_time() - t0) / (seconds * RATE) * 1e6


def _live_rate(seconds: float) -> float:
    live = Live(json.loads((ASSETS / "rig.json").read_text()), lambda msg: None, powered=True, seed=SEED)
    try:
        t0, s0 = time.process_time(), live.plant.t
        live.runner.advance(s0 + seconds)
        return (live.plant.t - s0) / (time.process_time() - t0)
    finally:
        if live.safety is not None:
            live.safety.close()


def main(seconds: float = 10.0) -> dict:
    out = {"plant_us": _plant_us(seconds / 2), "tick_us": _tick_us(seconds / 2), "live_rt": _live_rate(seconds)}
    print(f"plant {out['plant_us']:.1f} µs/step · tick {out['tick_us']:.1f} µs/tick · "
          f"live {out['live_rt']:.2f} sim s/CPU s ({seconds:g} s)")
    return out


if __name__ == "__main__":
    main(*(float(a) for a in sys.argv[1:]))
