"""PROTOTYPE of the emulator's cost: µs per plant step (0.1 ms) of the C core (hardened) over the co-simulation's six SERVO42D
models, with a crude shaft or the MuJoCo plant, against the Python firmware's (host/perf.py)."""
from __future__ import annotations

import ctypes
import math
import sys
import time

import numpy as np

from tests.conftest import cold_clocks
from tests.g474c import lib as c
from tests.g474c import world as W
from tests.g474c.settings import SettingsWorld


CRUDE = W.Plant


def ctypes_call_us(n: int = 200000) -> float:
    fw = c.FwC(0.0, hardened=True)
    t0 = time.perf_counter()
    for i in range(n):
        fw.run(i * 1e-4)
    return (time.perf_counter() - t0) / n * 1e6


def build(mu: bool, seed: int = 3):
    rng = np.random.default_rng(seed)
    abs0, cal, theta0 = W.cal_and_start(cold_clocks(seed), rng)
    if mu:
        from balance.plant import Plant as MP

        W.Plant = lambda a, clk, th, log: MP("golf", clocks=clk, powered=False, abs0=a)  # type: ignore[assignment]
    return SettingsWorld(abs0, cal, theta0, cold_clocks(seed), fw=c.FwC(0.0, hardened=True))


def run(w, seconds: float, coalesce: bool, en: float = 0.2) -> float:
    p, dt = w.p, 1e-4
    q0, k, frames = None, 0, []

    def feed(t):
        nonlocal q0, k
        if q0 is None and t >= en + 0.25:
            q0, k = np.array([w.fw.get(2, i) for i in range(6)]), 0
        while q0 is not None and k * 1.25e-3 + 0.5e-3 <= t:
            tag = k * 1.25e-3
            frames.append((tag + 0.125e-3 + 1.0e-3 * ((k * 7919) % 100) / 100, tag))
            k += 1
        frames.sort()
        while frames and frames[0][0] <= t:
            _, tag = frames.pop(0)
            w.usb(q0 + 0.05 * (1 - np.cos(2 * np.pi * 2.0 * tag)) * np.array([1, -1, 1, -1, 0.5, -0.5]), tag)

    t_start = None
    powered = False
    steps0 = p.s
    while p.t < seconds:
        t = p.t
        if t >= en + 0.4 and t_start is None:
            t_start, steps0 = time.process_time(), p.s
        if not powered and t >= en:
            print("enable:", w.power("enable") or "ok"); powered = True
        feed(t)
        if coalesce:
            nxt = min([b.next for b in w.buses] + [w.fw.next_wake, en if not powered else math.inf,
                      (frames[0][0] if frames else (k * 1.25e-3 + 0.5e-3 if q0 is not None else en + 0.25)), seconds])
            s_stop = math.ceil(max(nxt, p.t) / dt - 1e-9) if math.isfinite(nxt) else p.s
            if s_stop > p.s:
                if hasattr(p, "run") and not isinstance(p, CRUDE):
                    p.run(s_stop)
                else:
                    while p.s < s_stop:
                        p.step()
                continue
        w.step()
    return (time.process_time() - t_start) / (p.s - steps0) * 1e6


if __name__ == "__main__":
    print(f"ctypes fw.run (idle) {ctypes_call_us():.2f} us/call")
    for mu in (False, True):
        for co in (False, True):
            if mu and not co:
                continue
            w = build(mu)
            us = run(w, (float(sys.argv[1]) if len(sys.argv) > 1 else 3.0) + (2.0 if mu else 0.0), co, 2.0 if mu else 0.2)
            print(f"{'mujoco' if mu else 'crude '} coalesce={co}: {us:.1f} us/plant-step  state={w.fw.status(w.p.t)['state']} sent={len(w.sent)} fault={w.fw.status(w.p.t)['fault']!r}")
