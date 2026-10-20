"""What the catching pieces cost per step (the RL path: docs/catching.md §RL).

Measured with numpy on this machine, batched over N envs (µs per env-step
= wall / (N · steps)):
- predict: one RK4 step of the ball's flight (flight.accel ×4), N balls;
- setpoint: one quintic evaluation (pos, vel, acc) per env (traj.poly);
- meet: one traj.meet() (a batched search over the contact times);
- replan: one oracle replan (catching/oracle.py), the first of a golf
  100 mm catch: its dock fails, so it searches touches × start times, each
  with a nested dock check (hundreds of meet() calls). The oracle is an
  offline teacher; this is not on the RL step;
- plant: balance.plant.Plant.step (the MuJoCo plant with six virtual
  drives), for scale.

    uv run python -m catching.cost [-n 4096]
"""

from __future__ import annotations

import argparse
import json
import time

import numpy as np

from balance.ball import BALLS
from balance.plant import Plant

from . import oracle
from .flight import accel
from .machine import heave_cap, wait_z
from .stroke import free_fall
from .traj import G_MM, Path, meet, poly, quintics


def _time(fn, reps: int) -> float:
    fn()
    t0 = time.perf_counter()
    for _ in range(reps):
        fn()
    return (time.perf_counter() - t0) / reps


def measure(n: int = 4096, reps: int = 200) -> dict:
    ball = BALLS["golf"]
    v = np.random.default_rng(0).normal(0, 3, (n, 3))
    dt = 1e-3

    p0 = np.zeros((n, 3))

    def rk4():
        k1 = accel(v, ball)
        k2 = accel(v + dt / 2 * k1, ball)
        k3 = accel(v + dt / 2 * k2, ball)
        k4 = accel(v + dt * k3, ball)
        return p0 + dt / 6 * (v + 2 * (v + dt / 2 * k1) + 2 * (v + dt / 2 * k2) + v + dt * k3), \
            v + dt / 6 * (k1 + 2 * k2 + 2 * k3 + k4)

    c = quintics(np.full(n, 0.1), (0.0, 0.0, 0.0), (10.0, -500.0, -G_MM))
    tau = np.full((n, 1), 0.05)

    def setpoint():
        return poly(c, tau, 0), poly(c, tau, 1), poly(c, tau, 2)

    t = np.arange(0, 0.4, 1e-4)
    zb, vb = 20.0 - 0.5 * G_MM * t ** 2, -G_MM * t
    z0 = wait_z()

    def plan():
        meet(0.0, (z0, 0.0, 0.0), t, z0 + zb, vb, heave_cap, 30000.0)

    calls = [0]

    def counted(*a, **k):
        calls[0] += 1
        return meet(*a, **k)

    tf, bf, vf = free_fall(100.0, 0.0, ball)
    oracle.meet = counted
    try:
        t0 = time.perf_counter()
        oracle.replan(Path(z0, 0.0).cruise(0.005), tf, z0 + bf, vf, ball, [])
        replan_s = time.perf_counter() - t0
    finally:
        oracle.meet = meet

    p = Plant("golf")
    p.place_ball((0, 0), 0.0)
    return {"n": n, "predict_us_per_env_step": 1e6 * _time(rk4, reps) / n,
            "setpoint_us_per_env_step": 1e6 * _time(setpoint, reps) / n,
            "meet_ms_per_call": 1e3 * _time(plan, 20),
            "replan_s": replan_s, "replan_meet_calls": calls[0],
            "plant_us_per_step": 1e6 * _time(p.step, 2000)}


def main() -> None:
    ap = argparse.ArgumentParser(description="step cost of the catching pieces")
    ap.add_argument("-n", type=int, default=4096)
    print(json.dumps(measure(ap.parse_args().n), indent=1))


if __name__ == "__main__":
    main()
