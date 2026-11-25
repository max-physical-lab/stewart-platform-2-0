"""How evenly the C core (hardened, the real build's safety layer on) reads each drive's position, in the co-simulation.

    uv run python -m bench.read_cadence [seconds=6] [seed=3]      (a few wall seconds per sim second: run it with tools/run.sh)

SettingsWorld = the core over six SERVO42D models and CAN buses (tests/g474c/world.py); Enable, then the host's stream; every new position
reading (the core's `t_read` of a leg) is a sample. Prints per leg and pooled: median / p99 / std of the interval, mean Hz, and the
share of intervals that alternate short/long (the real board's 12/24 ms pattern, docs/hardware/controller-g474.md §5). The core's
build flags decide the schedule: A/B by compiling with -DFW_... in CFLAGS (the shared library is rebuilt by tests/g474c/lib.py).
"""
from __future__ import annotations

import sys

import numpy as np

from tests.conftest import cold_clocks
from tests.g474c import lib as c
from tests.g474c.settings import SettingsWorld
from tests.g474c.world import cal_and_start


def measure(seconds: float = 6.0, seed: int = 3) -> tuple[list[np.ndarray], list[float], list[float]]:
    rng = np.random.default_rng(seed)
    abs0, cal, theta0 = cal_and_start(cold_clocks(seed), rng)
    w = SettingsWorld(abs0, cal, theta0, cold_clocks(seed), fw=c.FwC(0.0, hardened=True))
    dt, stamps, last = w.p.dt, [[] for _ in range(6)], [float("nan")] * 6
    q0, k, frames = None, 0, []
    for s in range(int(seconds / dt)):
        t = s * dt
        if abs(t - 0.2) < dt / 2:
            w.power("enable")
        if abs(t - 0.45) < dt / 2:
            q0, k = np.array([w.fw.get(2, i) for i in range(6)]), 0
        while q0 is not None and k * 1.25e-3 + 0.5e-3 <= t:  # the host's 800 Hz stream, 0.125-1.125 ms in flight
            tag = k * 1.25e-3
            frames.append((tag + 0.125e-3 + 1.0e-3 * ((k * 7919) % 100) / 100, tag))
            k += 1
        frames.sort()
        while frames and frames[0][0] <= t:
            _, tag = frames.pop(0)
            w.usb(q0 + 0.05 * (1 - np.cos(2 * np.pi * 2.0 * tag)) * np.array([1, -1, 1, -1, 0.5, -0.5]), tag)
        w.step()
        if q0 is not None and w.fw.status(w.p.t)["state"] == 3 and s % 2 == 0:
            for i in range(6):
                tr = w.fw.get(4, i)
                if tr != last[i]:
                    stamps[i].append(tr)
                    last[i] = tr
    t0 = 0.6  # (the stream is on: the load from here)
    frames = [sum(1 for t, k, nb in w.wlog if k == bus and t >= t0) / (seconds - t0) for bus in (0, 1)]
    busy = [sum((47 + 8 * nb) * 1.15 / 500e3 for t, k, nb in w.wlog if k == bus and t >= t0) / (seconds - t0) for bus in (0, 1)]
    return [np.diff(np.array(x)) * 1e3 for x in stamps], frames, busy


def report(res) -> None:
    d, frames, busy = res
    def line(name, x):
        alt = np.mean((x[1:] > 1.6 * x[:-1]) | (x[:-1] > 1.6 * x[1:])) if len(x) > 2 else float("nan")
        print(f"{name}: n {len(x):4d}  median {np.median(x):5.2f}  p99 {np.percentile(x, 99):5.2f}  std {x.std():5.2f} ms  mean {1e3 / x.mean():5.1f} Hz  alternating {alt:4.0%}")
    for i, x in enumerate(d):
        line(f"leg {i}", x)
    line("all  ", np.concatenate(d))
    print(f"bus frames/s {frames[0]:.0f} {frames[1]:.0f}; wire busy (47+8n bits x1.15 stuffing, 500 kbps) {busy[0]:.1%} {busy[1]:.1%}")


if __name__ == "__main__":
    report(measure(float(sys.argv[1]) if len(sys.argv) > 1 else 6.0, int(sys.argv[2]) if len(sys.argv) > 2 else 3))
