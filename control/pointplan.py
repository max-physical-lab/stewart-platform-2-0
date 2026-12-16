"""The way to a new rest point: a time-optimal path for the ball from where it is to the target, within what the plate can give, that the
law follows with its feedforward (control/balancer.py) instead of chasing a step.

A step of the target is an error the LQR has never been designed for at that size: u saturates at the cap, the tilt rate at its bound, and the
ball arrives fast and goes past (SIM 12-14, 40 random balls: overshoot +4.9 mm on the no-cap law, from the long jumps). The plan asks the ball
for an acceleration within `share` of the cap and a jerk (the tilt's rate) within `jerk` of the rate bound, so the feedback keeps the rest to
correct the model's errors with.

The planner is Ruckig (jerk-limited online trajectory generation, the robotics community's standard; Berscheid & Kröger, RSS 2021): from the
ball's position, velocity and acceleration to rest at the target, per axis, phase-synchronised so a start from rest is a straight line whose
vector acceleration and jerk stay within the bounds (each axis's limit is the bound times its share of the direction)."""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import NDArray
from ruckig import InputParameter, Result, Ruckig, RuckigError, Synchronization, Trajectory

_FLOOR = 0.05  # of a bound: an axis the direction hardly uses still gets this much (Ruckig wants positive limits; it is a correction there)


class PointPlan:
    """A planned way to the rest point: `at(τ)` gives (r, ṙ, r̈) at τ s from the plan's start (mm, mm/s, mm/s²); past `duration` it is
    at rest on the target."""

    def __init__(self, traj: Trajectory):
        self._traj = traj
        self.duration = float(traj.duration)

    def at(self, tau: float) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
        p, v, a = self._traj.at_time(min(max(tau, 0.0), self.duration))
        return np.asarray(p, float), np.asarray(v, float), np.asarray(a, float)


def plan(pos, vel, acc, target, a_max: float, j_max: float, v_max: float) -> PointPlan | None:
    """The way from (pos, vel, acc) (mm, mm/s, mm/s², 2-vectors) to rest at `target` within |r̈| ≤ a_max, |r⃛| ≤ j_max, |ṙ| ≤ v_max
    along the straight direction. None where Ruckig finds none (the law then steps, as without a plan)."""
    pos, target = np.asarray(pos, float), np.asarray(target, float)
    d = target - pos
    n = math.hypot(d[0], d[1])
    share = np.full(2, 1 / math.sqrt(2)) if n < 1e-9 else np.abs(d) / n
    share = np.maximum(share, _FLOOR)
    inp = InputParameter(2)
    inp.current_position, inp.current_velocity, inp.current_acceleration = (
        list(pos),
        list(np.asarray(vel, float)),
        list(np.asarray(acc, float)),
    )
    inp.target_position, inp.target_velocity, inp.target_acceleration = list(target), [0.0, 0.0], [0.0, 0.0]
    inp.max_velocity, inp.max_acceleration, inp.max_jerk = list(v_max * share), list(a_max * share), list(j_max * share)
    inp.synchronization = Synchronization.Phase
    traj = Trajectory(2)
    try:
        ok = Ruckig(2).calculate(inp, traj) in (Result.Working, Result.Finished)
    except (
        RuckigError,
        ValueError,
    ):  # no way found (ValueError: a code the binding's Result does not name, -101 ErrorTrajectoryDuration)
        ok = False
    if not ok:
        return None
    return PointPlan(traj)
