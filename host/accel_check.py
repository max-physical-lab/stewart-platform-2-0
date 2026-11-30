"""The crank acceleration of a path, at the host tick, against accel_bound.A_LIM (X68, deg/s²).

Two uses, one formula: a certification (realscripts / realtwin: a pose path through the IK, sampled at the tick, refused past the cap, the
time and leg named) and the runtime guard (realrun: the commanded crank of every tick; past the cap it is a stop, not a smoother).
The path starts and ends at rest (the way home arrives at rest; a script fades to home), as traj_accel assumes.
"""

from __future__ import annotations

import math

import numpy as np

from .accel_bound import A_LIM, A_LIM_NOTE, within


def peak_accel(theta_deg, dt: float) -> tuple[float, int, int]:
    """(largest |a| deg/s², its sample k, its leg) of a uniformly sampled crank path (K×6 deg, spacing dt): the velocities between samples,
    the rest before the first and after the last; a[k] is the change at sample k."""
    th = np.asarray(theta_deg, float)
    v = np.vstack([np.zeros((1, th.shape[1])), np.diff(th, axis=0) / dt, np.zeros((1, th.shape[1]))])
    a = np.abs(np.diff(v, axis=0)) / dt
    k, leg = np.unravel_index(int(np.argmax(a)), a.shape)
    return float(a[k, leg]), int(k), int(leg)


def crank_path(ik, poses, rate: float) -> np.ndarray:
    """K×6 crank angles (deg) of a pose path sampled at the tick (rate, Hz), through the IK in its own branch (prev keeps it continuous).
    ValueError naming the sample where a leg cannot close."""
    prev, out = None, []
    for k, pose in enumerate(poses):
        q, ok = ik.reach(np.asarray(pose, float), prev=prev)
        if not ok.all():
            raise ValueError(f"the path leaves the crank's reach at t = {k / rate:.4f} s (leg {int(np.flatnonzero(~ok)[0])})")
        out.append(np.degrees(q))
        prev = q
    return np.array(out)


def ticks(plan, rate: float) -> list:
    """The poses the host commands of a plan, one a tick (rate, Hz) from its start through the first tick at or past its end (where the
    plan stands at its end: the runtime's tick asks it there). To int(T·rate) only, a move shorter than its last tick (0.03 mm at speed 1:
    T 6.24 ms) was cut while still moving and read as stopping in one tick (5,591 deg/s², refused at home on the bench, 11-30)."""
    return [plan(i / rate) for i in range(int(math.ceil(plan.T * rate)) + 1)]


def check_poses(rig: dict, poses, rate: float, what: str) -> None:
    """ValueError unless the pose path's crank (through the IK of `rig`, at the tick) is within the cap (the certification's use)."""
    from kin.crank import CrankIK  # the certify worker and the way home, not the runtime guard

    refuse_if_over(crank_path(CrankIK(rig), poses, rate), 1 / rate, what)


def refuse_if_over(theta_deg, dt: float, what: str) -> None:
    """ValueError when the path's crank acceleration is not within the cap: names the time, the leg and the value (refused, not smoothed)."""
    acc, k, leg = peak_accel(theta_deg, dt)
    if not within(acc):
        raise ValueError(f"{what}: crank acceleration {acc:,.0f} deg/s² at t = {k * dt:.4f} s (leg {leg}) > {A_LIM:,.0f} deg/s² "
                         f"({A_LIM_NOTE}): refused, not smoothed (X68)")


class AccelGuard:
    """The runtime detector (realrun): the commanded crank of each tick. The first two commanded ticks after the drives come on set the
    velocity reference (the enable gap is a position step, bounded by the tick's jump check); from the third, |Δv/Δt| is held to the cap.
    Δt is the time between the two velocities, (dt + dt_prev)/2 (each is the slope over its interval, at its middle): the second divided
    difference, a weighted mean of the acceleration over the two intervals. With dt alone, a tick late by a period read a path 1.5× too
    fast (11-30: Excite ×0.25, 3,963 deg/s² at its peak, read 5,840 on a loaded computer and the host stopped).
    `push` raises RuntimeError past it: the host dies, the drives are stopped and the failure is logged (a detector, not a smoother)."""

    def __init__(self):
        self.reset()

    def reset(self) -> None:
        self.n, self.prev_t, self.prev_q, self.prev_v, self.prev_dt = 0, 0.0, np.zeros(6), np.zeros(6), 0.0

    def push(self, t: float, q_rad) -> None:
        q = np.degrees(np.asarray(q_rad, float))
        if self.n >= 1 and t > self.prev_t:
            dt = t - self.prev_t
            v = (q - self.prev_q) / dt
            if self.n >= 2:
                a = np.abs(v - self.prev_v) / ((dt + self.prev_dt) / 2)
                leg = int(np.argmax(a))
                if not within(float(a[leg])):
                    raise RuntimeError(f"the commanded crank accelerates {a[leg]:,.0f} deg/s² (leg {leg}, t = {t:.4f} s) > "
                                       f"{A_LIM:,.0f} deg/s² ({A_LIM_NOTE}): stopped (X68)")
            self.prev_v, self.prev_dt = v, dt
        self.n += 1
        self.prev_t, self.prev_q = t, q
