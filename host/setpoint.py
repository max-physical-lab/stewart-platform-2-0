"""Streaming setpoint shaping on the host: the user's slider pose arrives at
UI rate (~60 Hz, jittery, in steps); the host turns it into a smooth pose at
its own tick (800 Hz) before IK. Per axis a critically damped second-order
filter pulls toward the target,
    a = ωn²(r − x) − 2ωn·v,
and the step is held to what the drives can follow, in joint space on the
actual motion (host/plan.py StreamBudget, at the setpoint's own pose,
refreshed every REFRESH s while it moves): the whole acceleration vector is
scaled so no leg's motor acceleration exceeds its room, at the peak of the
drives' answer to a step to it (Local.peak: the servo's catch-up overshoots
the steady A·a 1.25–1.41×, coupled through the legs' inertia), then the whole
velocity so no crank rate (J·v) exceeds W, then the step that made, again
(capping turns v). Uniform scaling keeps the direction, so a single axis
gets the full budget and several share it. Not covered: a step on top of
one still ringing, worst a reversal at full acceleration (a 2·room jump:
≤ (2κ − 1)/κ = 1.29 room, 1.18 measured on a yaw target flipped mid-way at W 616 RPM),
paid from the chatter half and TORQUE_SHARE.
Taken over faster than W (a planned move cut short: its peak is past W), the
filter first brakes along v until the crank rates are back within W, never
a jump in speed: as hard as the room left by the extra chatter, (over − 1)·C,
allows (at least BRAKE_MIN of it), so the brake firms up as it slows.
ωn sets how quickly a held target is reached (≈ 4.7/ωn s to 1 %).
"""

from __future__ import annotations

import numpy as np

from .plan import Local, StreamBudget

OMEGA = 25.0  # rad/s: ~0.19 s to settle on a released slider
MAX_DT = 0.01  # s
BRAKE_MIN = 0.1  # of the room
# s of host time between budget evaluations while moving (a dynamics model,
# ~1 ms): the crank rates overrun W by the change of J in between, measured
# 2 % at 8 ms on a fast stream at x = ±25 mm (W 458 RPM; slower W, less)
REFRESH = 8e-3


def _fit(M: np.ndarray, u: np.ndarray, cap, s_max: float = 1.0) -> float:
    """The largest s ≤ s_max with |M·u|_i·s ≤ cap_i for every row i."""
    return _cap(np.abs(M @ u), cap, s_max)


def _cap(d: np.ndarray, cap, s_max: float = 1.0) -> float:
    """The largest s ≤ s_max with d_i·s ≤ cap_i (d ≥ 0: a need homogeneous in s)."""
    with np.errstate(divide="ignore"):
        return float(min(s_max, np.min(np.where(d > 0, cap / d, np.inf))))


SNAP = 1e-4  # mm, deg: closer than this and slower than moving(): at the target


class StreamFilter:
    def __init__(self, budget: StreamBudget, start=None, omega: float = OMEGA):
        self.budget, self.omega = budget, omega
        self.x, self.v = np.zeros(6) if start is None else np.array(start, float), np.zeros(6)
        self.target = self.x.copy()
        self.w_cap = np.full(6, budget.W)
        self.last: float | None = None
        self.local: Local | None = None
        self.since = -np.inf

    def _refresh(self, t: float) -> None:
        """The budget at x, at most REFRESH s old while moving; past the edge
        of reach (the host holds the last reachable setpoint) the last one stands."""
        still = not self.v.any() and np.array_equal(self.x, self.target)
        if self.local is not None and (t - self.since < REFRESH or still):
            return
        self.local = self.budget.at(self.x) or self.local
        if self.local is None:
            raise ValueError(f"stream filter: no budget at {self.x.tolist()}")
        self.since = t

    def at(self, t: float) -> np.ndarray:
        """Advance the shaped setpoint to host time t (s); the pose."""
        # a long gap (e.g. after a planned move held the setpoint) is not one
        # explicit-Euler step: the filter is at rest there anyway
        dt = 0.0 if self.last is None else min(max(0.0, t - self.last), MAX_DT)
        self.last = t if self.last is None else max(self.last, t)  # a clock going back integrates nothing twice
        self._refresh(self.last)
        J, room = self.local.J, self.local.room
        over = 1 / _fit(J, self.v, self.w_cap, np.inf)  # the fastest crank rate, in W
        if over > 1:  # brake: dv = −s·v·dt with A·(s·v) at what the chatter leaves, stopping at W
            left = np.maximum(BRAKE_MIN * room, room - (over - 1) * self.budget.C)
            s = _cap(self.local.peak(self.v), left, np.inf)
            self.v *= max(1 - s * dt, 1 / over)
            self.x = self.x + self.v * dt
            return self.x.copy()
        a = self.omega ** 2 * (self.target - self.x) - 2 * self.omega * self.v
        v = self.v + _cap(self.local.peak(a), room) * a * dt
        v *= _fit(J, v, self.w_cap)
        if dt > 0:  # the cap turns v (uniform scaling): the step it makes, rechecked;
            # a blend of two velocities within W stays within W
            a = (v - self.v) / dt
            v = self.v + _cap(self.local.peak(a), room) * a * dt
        self.v = v
        self.x = self.x + self.v * dt
        if not self.moving() and np.abs(self.target - self.x).max() < SNAP:  # arrived: exactly, so still
            self.x, self.v = self.target.copy(), np.zeros(6)  # (it stalled ULPs short, the budget refreshed 125/s)
        return self.x.copy()

    def set(self, pose) -> None:
        """The latest command from the UI."""
        self.target = np.array(pose, float)

    def reset(self, pose, vel=None) -> None:
        """Take over at a pose and velocity (pose units/s), aiming there: a
        planned move handing over at its end (at rest) or cut short by a new stream."""
        self.x = np.array(pose, float)
        self.v = np.zeros(6) if vel is None else np.array(vel, float)
        self.target = self.x.copy()
        self.last, self.since = None, -np.inf

    def moving(self) -> bool:
        """Still on its way (faster than 1 µm/s or 0.001°/s on some axis)."""
        return bool((np.abs(self.v) > 1e-3).any())
