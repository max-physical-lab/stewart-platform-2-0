"""The way to a new rest point: a time-optimal path for the ball along the straight line from where it is to the target, within what the plate
can give, that the law follows with its feedforward (control/balancer.py) instead of chasing a step.

A step of the target is an error the LQR has never been designed for at that size: u saturates at the cap, the tilt rate at its bound, and the
ball arrives fast and goes past (SIM 12-14, 40 random balls: overshoot +4.9 mm on the no-cap law, from the long jumps). The plan asks the ball
for an acceleration within a share of the cap and a jerk (the tilt's rate) within a share of the rate bound, so the feedback keeps the rest to
correct the model's errors with.

**The way stays on the plate by construction.** It is a point moving along the segment from the ball to the target, never back and never past
the end, so it is never farther out than the ball is or the target is (a disk is convex). It takes over the ball's speed toward the target, up to
what can still stop there. The rest of the ball's motion, across the line or away from the target, is not on the way: that is an error, and the
feedback brakes it with all the plate can give. A way that took it over would have to stop it within the way's own smaller share, and run off
the plate meanwhile (#1911).

The planner is Ruckig (jerk-limited online trajectory generation, the robotics community's standard; Berscheid & Kröger, RSS 2021), in the one
dimension along the line."""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import ArrayLike, NDArray
from ruckig import InputParameter, Result, Ruckig, RuckigError, Trajectory


class PointPlan:
    """A planned way to the rest point: `at(τ)` gives (r, ṙ, r̈) at τ s from the plan's start (mm, mm/s, mm/s²); past `duration` it is
    at rest on the target."""

    def __init__(self, traj: Trajectory, start: NDArray[np.float64], u: NDArray[np.float64]):
        self._traj, self._start, self._u = traj, start, u
        self.duration = float(traj.duration)

    def at(self, tau: float) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
        (s,), (v,), (a,) = self._traj.at_time(min(max(tau, 0.0), self.duration))
        return self._start + s * self._u, v * self._u, a * self._u


def _stops_within(n: float, a_max: float, j_max: float) -> float:
    """A speed (mm/s) that can be brought to zero within n mm from a level start: a brake at a_max reached and left at j_max takes
    v²/(2·a_max) + v·a_max/(2·j_max), and one too short to reach a_max less than that."""
    c = a_max * a_max / (2 * j_max)
    return math.sqrt(c * c + 2 * a_max * n) - c


def plan(
    pos: ArrayLike, vel: ArrayLike, target: ArrayLike, a_max: float, j_max: float, v_max: float
) -> PointPlan | None:
    """The way for a ball at `pos` with speed `vel` (mm, mm/s, 2-vectors) to rest at `target` along the segment between them, within
    |r̈| ≤ a_max, |r⃛| ≤ j_max, |ṙ| ≤ v_max. None where there is none (the ball is there, or Ruckig finds none): the law then steps, as without a
    plan."""
    start = np.asarray(pos, float)
    d = np.asarray(target, float) - start
    n = math.hypot(d[0], d[1])
    if n < 1e-9:
        return None
    u = d / n
    inp = InputParameter(1)
    inp.current_velocity = [min(max(float(u @ np.asarray(vel, float)), 0.0), _stops_within(n, a_max, j_max), v_max)]
    inp.target_position = [n]
    inp.max_velocity, inp.max_acceleration, inp.max_jerk = [v_max], [a_max], [j_max]
    traj = Trajectory(1)
    try:
        ok = Ruckig(1).calculate(inp, traj) in (Result.Working, Result.Finished)
    except (RuckigError, ValueError):  # (ValueError: a code the binding's Result does not name)
        ok = False
    return PointPlan(traj, start, u) if ok else None
