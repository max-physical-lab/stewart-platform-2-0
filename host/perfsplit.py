"""Each layer's share of the simulator's cost (docs/simulation.md: what an RL
loop can skip): `uv run python -m host.perfsplit [steps]`. The live
machine's configuration (clocked drives, host/perf.py SEED), holding pose 0,
the ball parked (no contact, no camera sightline: a balancing run's shares
differ). Absolute times swing with the computer's load (CPU time too: busy
Macs move work to slower cores); the shares are what to compare. Each
layer is timed alone, called as the plant or the runner calls it. The
plant step three ways: one kernel call per step (Plant.step), a run of
steps in one call (Plant.run: what the runner hands it between events),
and in Python (Plant(fast=False), the reference); and the kernel's step with
every declared pair collided (balance/gate.py off: the narrowphase it skips).
"""

from __future__ import annotations

import sys
import time

import mujoco
import numpy as np

from balance.params import DETENT, DETENTS, FRICTION, OMEGA_C
from balance.plant import Plant
from balance.sensor import Sensor
from balance.stepper import Stepper

from .host import Host
from .machine import SimMachine, machine_clocks
from .rate import RATE
from .perf import SEED
from .runner import Runner


def _us(fn, n: int) -> float:
    t0 = time.process_time()
    for _ in range(n):
        fn()
    return (time.process_time() - t0) / n * 1e6


def _batched_us(p: Plant, n: int) -> float:
    """A plant step of a run of n (balance/stepper.py: one call)."""
    t0 = time.process_time()
    p.run(p.s + n)
    return (time.process_time() - t0) / n * 1e6


def _tick_us(lumped: bool, ticks: int) -> float:
    clocks, tim = machine_clocks(np.random.default_rng(SEED))
    p = Plant("golf", clocks=None if lumped else clocks)
    run = Runner(Host(p.rig, RATE), SimMachine(p) if lumped else SimMachine(p, tim=tim))
    t0 = time.process_time()
    run.advance(p.t + ticks / RATE)
    return (time.process_time() - t0) / ticks * 1e6


def main(n: int = 20000) -> dict:
    clocks, tim = machine_clocks(np.random.default_rng(SEED))
    p, py, ug = (Plant("golf", clocks=clocks, fast=f) for f in (True, False, True))
    ug._stepper = Stepper(ug, ug.bank, (DETENT, DETENTS, FRICTION, OMEGA_C), gating=False)
    for q in (p, ug):
        q.step()  # its kernels compiled (or read from the cache) before any clock starts
    m = SimMachine(Plant("golf", clocks=clocks), tim=tim)
    # cam made before the plant loop: its first update takes that loop's n steps' exposures (one per
    # 83), so its n calls cost what n steps of camera cost (keep "camera" after "plant")
    st, host, cam = m.status(), Host(p.rig, RATE), Sensor(p)
    th = np.zeros(p.n)
    bank, drag = p.bank, p._drag
    assert bank is not None and drag is not None  # the full plant
    out = {"plant": _us(p.step, n), "batched": _batched_us(p, n), "python": _us(py.step, n), "ungated": _us(ug.step, n),
           "mj_step": _us(lambda: mujoco.mj_step(ug.m, ug.d), n), "drives": _us(lambda: bank.step(p.t, th, th), n),
           "drag": _us(lambda: drag(p.d, p.push), n), "camera": _us(cam.update, n),
           "machine": _us(m.step, n), "host_tick": _us(lambda: host.tick(m.t, st), n // 10),
           "tick": _tick_us(False, n // 12), "tick_lumped": _tick_us(True, n // 12)}
    step, tick = out["plant"], out["tick"]
    print(f"plant step {step:.1f} µs ({out['batched']:.1f} batched, {out['ungated']:.1f} pairs ungated, "
          f"{out['python']:.1f} in Python): " + ", ".join(
        f"{k} {100 * out[k] / step:.0f} %" for k in ("drives", "drag", "camera"))
          + f"; mj_step (pairs ungated) {100 * out['mj_step'] / out['ungated']:.0f} % of the ungated step")
    print(f"firmware + CAN: machine step {100 * (out['machine'] / step - 1):+.0f} % on a plant step; "
          f"tick {tick:.0f} µs: plant steps {100 * 12.5 * step / tick:.0f} %, host IK {100 * out['host_tick'] / tick:.0f} %, "
          f"a lumped tick {100 * (out['tick_lumped'] / tick - 1):+.0f} %")
    return out


if __name__ == "__main__":
    main(*(int(a) for a in sys.argv[1:]))
