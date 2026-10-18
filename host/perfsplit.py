"""Each layer's share of the simulator's cost (docs/simulation.md: what an RL
loop can skip): `uv run python -m host.perfsplit [steps]`. The live
machine's configuration (clocked drives, host/perf.py SEED), holding pose 0,
the ball parked (no contact, no camera sightline: a balancing run's shares
differ). Absolute times swing with the computer's load (CPU time too: busy
Macs move work to slower cores); the shares are what to compare. Each
layer is timed alone, called as the plant or the runner calls it.
"""

from __future__ import annotations

import sys
import time

import mujoco
import numpy as np

from balance.ball import drag
from balance.plant import Plant
from balance.sensor import Sensor

from .host import Host
from .machine import SimMachine, machine_clocks
from .perf import SEED
from .runner import Runner


def _us(fn, n: int) -> float:
    t0 = time.process_time()
    for _ in range(n):
        fn()
    return (time.process_time() - t0) / n * 1e6


def _tick_us(lumped: bool, ticks: int) -> float:
    clocks, tim = machine_clocks(np.random.default_rng(SEED))
    p = Plant("golf", clocks=None if lumped else clocks)
    run = Runner(Host(p.rig, 800.0), SimMachine(p, **({} if lumped else {"tim": tim})))
    t0 = time.process_time()
    run.advance(p.t + ticks / 800.0)
    return (time.process_time() - t0) / ticks * 1e6


def main(n: int = 20000) -> dict:
    clocks, tim = machine_clocks(np.random.default_rng(SEED))
    p = Plant("golf", clocks=clocks)
    dv, m = p.drives[0], SimMachine(Plant("golf", clocks=clocks), tim=tim)
    # cam made before the plant loop: its first update takes that loop's n steps' exposures (one per
    # 83), so its n calls cost what n steps of camera cost (keep "camera" after "plant")
    st, host, cam = m.status(), Host(p.rig, 800.0), Sensor(p)
    out = {"plant": _us(p.step, n), "mj_step": _us(lambda: mujoco.mj_step(p.m, p.d), n),
           "riders": _us(p._riders, n), "drives": 6 * _us(lambda: dv.step(p.t, 0.0, 0.0), n),
           "drag": _us(lambda: drag(p.m, p.d, p.ball), n), "camera": _us(cam.update, n),
           "machine": _us(m.step, n), "host_tick": _us(lambda: host.tick(m.t, st), n // 10),
           "tick": _tick_us(False, n // 12), "tick_lumped": _tick_us(True, n // 12)}
    step, tick = out["plant"], out["tick"]
    print(f"plant step {step:.1f} µs: " + ", ".join(
        f"{k} {100 * out[k] / step:.0f} %" for k in ("mj_step", "riders", "drives", "drag", "camera")))
    print(f"firmware + CAN: machine step {100 * (out['machine'] / step - 1):+.0f} % on a plant step; "
          f"tick {tick:.0f} µs: plant steps {100 * 12.5 * step / tick:.0f} %, host IK {100 * out['host_tick'] / tick:.0f} %, "
          f"a lumped tick {100 * (out['tick_lumped'] / tick - 1):+.0f} %")
    return out


if __name__ == "__main__":
    main(*(int(a) for a in sys.argv[1:]))
