"""The way to a new rest point: a time-optimal path for the ball along the straight line from where it is to the target, within what the plate
can give, that the law follows with its feedforward (control/balancer.py) instead of chasing a step.

A step of the target is an error the LQR has never been designed for at that size: u saturates at the cap, the tilt rate at its bound, and the
ball arrives fast and goes past (SIM 12-14, 40 random balls: overshoot +4.9 mm on the no-cap law, from the long jumps). The plan asks the ball
for an acceleration within a share of the cap and a jerk (the tilt's rate) within a share of the rate bound, so the feedback keeps the rest to
correct the model's errors with.

**A way from the ball stays on the plate by construction.** It is a point moving along the segment from the ball to the target, never back and never past
the end, so it is never farther out than the ball is or the target is (a disk is convex). It takes over the ball's speed toward the target, up to
what can still stop there. The rest of the ball's motion, across the line or away from the target, is not on the way: that is an error, and the
feedback brakes it with all the plate can give. A way that took it over would have to stop it within the way's own smaller share, and run off
the plate meanwhile (#1911).

**A target told while a way is walked, or once it is** (`onward`): the next way starts from this one's own point, speed and acceleration, so the point
the law follows does not jump (its jerk does, and with it the tilt asked for, by up to 560 mm/s² in one tick) and the feedback stays small. A way begun
anew from the ball drops the motion in progress; the feedback then has all of it to undo, at the tilt's rate bound, and targets told 0.4–0.7 s apart
take the ball off the plate that way (SIM 12-24). So does one told just after a way has ended, on a plate that follows 40 ms late: it still leans to
stop the ball. Such a way can leave the segment while it turns: one that would go farther out than OUT_MM is not walked.

**A ball that is thrown** (`throw`) is to have a speed at a place, and no way planned beforehand gives it one: a ball at rest holds to a lean that is
its own, and one that is not round goes faster and slower by tens of mm/s as it rolls (REAL 12-25: 21 and 30 mm/s of 50 asked; SIM, 160 such pushes: 0.4 to
2.3 of the speed). So the ball leads its run-up, and the law lets go of it by what it sees it do.

The planner is Ruckig (jerk-limited online trajectory generation, the robotics community's standard; Berscheid & Kröger, RSS 2021): in the one
dimension along the line, and onward in both axes. An axis's bounds there are its part, cos θ or sin θ, of the plan's, so the vector stays within
them at any angle, and of a few θ the quickest way is walked: an even split alone leaves a way along one axis too little to stop with where the one
before it could, and the whole bounds on each axis ask √2 of them at 45°, which a plate that follows 40 ms late does not give (12-24)."""

from __future__ import annotations

import math
from typing import Protocol

import numpy as np
from numpy.typing import ArrayLike, NDArray
from ruckig import ControlInterface, InputParameter, Result, Ruckig, RuckigError, Trajectory

THROW_JERK = 3500.0  # mm/s³ (32 deg/s of tilt): 0.65 of the law's rate bound in SIM
LET_GO = 0.97  # of the speed asked: a thrown ball that has it is let go of
LET_GO_MM = 20.0  # past the point it is thrown through: there at the latest
EASY = 1.3  # times the speed asked: a ball up to so fast on its run-up is not braked
HELD_MM, HELD_S = 1.0, 0.2  # a ball on its run-up that has not come this much farther for this long is held
HELD_JERK = 600.0  # mm/s³: how fast the plate then leans more, until it goes
OUT_MM = 115.0  # mm from the plate's centre: 5 inside the rail (host/base/tracking.py RAIL_MM), for the ball's error from the way
SPLITS_DEG = (15.0, 30.0, 45.0, 60.0, 75.0)  # θ: how `onward` shares the bounds between the axes


class Way(Protocol):
    """What the ball is led along: a PointPlan, a RunUp, or a path (control/reference.py)."""

    def at(self, tau: float) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]: ...


class PointPlan:
    """A planned way to the rest point: `at(τ)` gives (r, ṙ, r̈) at τ s from the plan's start (mm, mm/s, mm/s²); past `duration` it is
    at rest on the target."""

    thrown = False

    def __init__(
        self,
        traj: Trajectory,
        start: NDArray[np.float64],
        axes: NDArray[np.float64],
        target: NDArray[np.float64],
    ):
        """`axes`: the plate direction of each of `traj`'s dimensions (n, 2), from `start`."""
        self._traj, self._start, self._axes, self.target = traj, start, axes, target
        self.duration = float(traj.duration)

    def at(self, tau: float) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
        s, v, a = self._traj.at_time(min(max(tau, 0.0), self.duration))
        return self._start + s @ self._axes, v @ self._axes, a @ self._axes


class RunUp:
    """The way of a ball that is thrown: along the velocity `vel` asked, up to its speed as `traj` has it and on at it, until the law lets go of the ball
    (`lead`). It is where the ball is along that line, so the law corrects the ball's speed and what it is off the line, and never hurries it after a
    point that has gone ahead. A ball that is a little fast (EASY) goes on so: braked, it would be too slow at its next uneven spot. It ends without a
    throw after twice the time that a ball which rolls freely takes."""

    target, thrown = None, True

    def __init__(
        self, traj: Trajectory, start: NDArray[np.float64], past: NDArray[np.float64], vel: NDArray[np.float64]
    ):
        self._traj, self._start, self._speed = traj, start, math.hypot(vel[0], vel[1])
        self._u = vel / self._speed
        self._n = float(self._u @ (past - start))  # mm along the line to the point it is thrown through
        self.duration = 2 * (float(traj.duration) + max(self._n, 0.0) / self._speed)
        self._pos, self._vel = start, np.zeros(2)  # where the ball is and how fast it goes (mm, mm/s, plate)
        self._s, self._v = 0.0, 0.0  # mm along the line that it has come, and its speed that way (mm/s)
        self._far, self._far_at = 0.0, 0.0  # the farthest it has come, in steps of HELD_MM, and when (s)
        self._lean = 0.0  # mm/s²: what the plate leans to a ball that is held, over what the speed asks

    def lead(self, pos: ArrayLike, vel: ArrayLike, tau: float) -> bool:
        """The ball is at `pos` with `vel` at `tau`: the way goes on from there. Whether it is to be let go of now: past the point, with the speed asked or
        more (a ball that is braked first is too slow by the time that it is seen to be), and with any speed once it is LET_GO_MM past."""
        self._pos, self._vel = np.asarray(pos, float), np.asarray(vel, float)
        self._s, self._v = float(self._u @ (self._pos - self._start)), float(self._u @ self._vel)
        if self._s >= self._far + HELD_MM:
            self._far, self._far_at = self._s, tau
        self._lean = HELD_JERK * max(tau - self._far_at - HELD_S, 0.0)
        past = self._s - self._n
        return past >= 0 and (self._v >= LET_GO * self._speed or past >= LET_GO_MM)

    def at(self, tau: float) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
        _, v, a = self._traj.at_time(max(tau, 0.0))
        fast = min(max(self._v, v[0]), EASY * v[0])
        return self._start + self._s * self._u, fast * self._u, (a[0] + self._lean) * self._u

    def left(self, tau: float) -> tuple[NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]]:
        """What the next way goes on from: the ball itself, which need not go as this way asks (a hand may hold it), and the plate's lean."""
        return self._pos, self._vel, self.at(tau)[2]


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
    start, to = np.asarray(pos, float), np.asarray(target, float)
    d = to - start
    n = math.hypot(d[0], d[1])
    if n < 1e-9:
        return None
    u = d / n
    inp = InputParameter(1)
    inp.current_velocity = [min(max(float(u @ np.asarray(vel, float)), 0.0), _stops_within(n, a_max, j_max), v_max)]
    inp.target_position = [n]
    inp.max_velocity, inp.max_acceleration, inp.max_jerk = [v_max], [a_max], [j_max]
    traj = _solved(inp)
    return None if traj is None else PointPlan(traj, start, u[None], to)


def throw(pos: ArrayLike, past: ArrayLike, v: ArrayLike, a_max: float) -> RunUp | None:
    """The run-up that takes a ball at rest at `pos` past `past` at the velocity `v`, within THROW_JERK and `a_max`. None where there is none."""
    vel = np.asarray(v, float)
    inp = InputParameter(1)
    inp.control_interface = ControlInterface.Velocity
    inp.target_velocity, inp.max_acceleration, inp.max_jerk = [math.hypot(vel[0], vel[1])], [a_max], [THROW_JERK]
    traj = _solved(inp)
    return None if traj is None else RunUp(traj, np.asarray(pos, float), np.asarray(past, float), vel)


def onward(way: Way, tau: float, target: ArrayLike, a_max: float, j_max: float, v_max: float) -> PointPlan | None:
    """The way to rest at `target` from where `way` is at `tau`, with the speed and acceleration it has there (a RunUp: `left`), within the bounds of
    `plan`: the quickest over SPLITS_DEG and the target's own direction. None where each would go farther out than OUT_MM, its start and its target are, or
    there is none."""
    (start, v, a), to = way.left(tau) if isinstance(way, RunUp) else way.at(tau), np.asarray(target, float)
    dx, dy = np.abs(to - start)
    ways = []
    for split in (min(max(math.degrees(math.atan2(dy, dx)), 5.0), 85.0), *SPLITS_DEG):
        part = np.array([math.cos(math.radians(split)), math.sin(math.radians(split))])
        inp = InputParameter(2)
        inp.current_velocity, inp.current_acceleration, inp.target_position = v, a, to - start
        inp.max_velocity, inp.max_acceleration, inp.max_jerk = v_max * part, a_max * part, j_max * part
        if (traj := _solved(inp)) is not None:
            ways.append(PointPlan(traj, start, np.eye(2), to))
    most = max(OUT_MM, math.hypot(*start), math.hypot(*to)) + 1e-6
    for onto in sorted(ways, key=lambda w: w.duration):
        if all(math.hypot(*onto.at(x)[0]) <= most for x in np.linspace(0, onto.duration, 40)):
            return onto
    return None


def _solved(inp: InputParameter) -> Trajectory | None:
    traj = Trajectory(inp.degrees_of_freedom)
    try:
        ok = Ruckig(inp.degrees_of_freedom).calculate(inp, traj) in (Result.Working, Result.Finished)
    except (RuckigError, ValueError):  # (ValueError: a code the binding's Result does not name)
        ok = False
    return traj if ok else None
