"""Streaming setpoint shaping on the host: the user's slider pose arrives at
UI rate (~60 Hz, jittery, in steps); the host turns it into a smooth pose at
its own tick (800 Hz) before IK. Per axis a critically damped second-order
filter pulls toward the target,
    a = ωn²(r − x) − 2ωn·v,
and the step is held to what the drives can follow, in joint space on the
actual motion (host/streambudget.py StreamBudget, at the setpoint's own pose,
refreshed every REFRESH s while it moves): the whole acceleration vector is
scaled so no leg's motor acceleration exceeds its room, at the peak of the
drives' answer to a step to it (Local.peak: the servo's catch-up overshoots
the steady A·a 1.25–1.41×, coupled through the legs' inertia), then the whole
velocity so no crank rate (J·v) exceeds W, then the step that made, again
(capping turns v). Uniform scaling keeps the direction, so a single axis
gets the full budget and several share it. Not covered: a step on top of
one still ringing, worst a reversal at full acceleration (a 2·room jump:
≤ (2κ − 1)/κ = 1.29 room, 1.18 measured on a yaw target flipped mid-way at W 616 RPM),
paid from the chatter half and TORQUE_SHARE. A flip (M6: a target set behind the moving
stream, StreamFilter.set) is braked instead: v to a stop at the room on the moving legs,
never through zero, then the spring from rest. The spring alone caps its command on the
largest leg, so a sideways flip leaves the reversing leg a weak brake and it runs on.
Taken over faster than W (a planned move cut short: its peak is past W), the
filter first brakes along v until the crank rates are back within W, never
a jump in speed: as hard as the room left by the extra chatter, (over − 1)·C,
allows (at least BRAKE_MIN of it), so the brake firms up as it slows.
ωn sets how quickly a held target is reached (≈ 6.6/ωn s to 1 %, measured: 144 ms at 50).
A step too large for the room to follow linearly is approached at the speed
the room can stop, √(2A·|e|) (setpoint_kernel.shape_accel, ArduPilot's
sqrt_controller), so a raised ωn never runs past a large step.

The step's arithmetic is host/setpoint_kernel.py (numba, bit for bit what numpy
computed there: 55 → 6 µs a tick at 800 Hz, 44 → 5 ms of every sim second); this
file keeps the clock, the budget refresh (StreamBudget.at, ~315 µs every REFRESH:
now most of the filter's cost) and the state.
"""

from __future__ import annotations

import numpy as np

from . import setpoint_kernel as kern
from .safety.accel import CrankCap
from .streamparts import Budget, GravityLimit, Local

from .setpoint_kernel import BRAKE_MIN, MOVING, SNAP  # noqa: F401 (BRAKE_MIN, SNAP re-exported: the filter's constants)

# rad/s: the setpoint's bandwidth, bounded by what it reconstructs: the page's targets, a 60 Hz staircase (the drives' loop is 250-330
# rad/s, ζ 0.3: not binding). (50/377)² = 1.8 % of the stair's fundamental passes. Measured on the filter (11-30, a ±8 mm sine sent at
# 60 Hz; peak acceleration held to the room at every ωn): 25 → 50 lag 86 → 46 ms, 1 Hz gain 0.935 → 0.982, a 10 mm step 90 % in
# 156 → 85 ms and 99 % in 270 → 144 ms. Past ~60 the stair's acceleration ripple starts to show (docs/unify-plan/17-limits.md row 4)
OMEGA = 50.0
MAX_DT = 0.01  # s
# s of host time between budget evaluations while moving (a dynamics model,
# ~1 ms): the crank rates overrun W by the change of J in between, measured
# 2 % at 8 ms on a fast stream at x = ±25 mm (W 458 RPM; slower W, less)
REFRESH = 8e-3


class StreamFilter:
    def __init__(self, budget: Budget, start=None, omega: float = OMEGA, holds=None, crank: CrankCap | None = None):
        """holds(pose) -> bool: gravity leaves the drives room there (StreamBudget.holds on a model of its
        own): after a refusal a new target is taken only where it holds (None: every one). crank: each step read as
        the runtime guard reads the commanded crank, and scaled back within the cap (host/safety/accel.py; None: J = I, the kernel's is exact)."""
        self.budget, self.omega, self.holds, self.crank = budget, omega, holds, crank
        self.x, self.v = np.zeros(6) if start is None else np.array(start, float), np.zeros(6)
        self.target = self.x.copy()
        self.last: float | None = None
        self.local: Local | None = None
        self.since = -np.inf
        self._packed: tuple[Local | None, np.ndarray] = (None, np.zeros(kern.PACK))  # the local's pack, for the kernel
        self._scratch = np.empty(kern.SCRATCH)
        self.good = self.x.copy()  # the last pose its budget held at (where a refused stream stops)
        self.refused: str | None = None  # why it stopped short (a gravity limit), till taken (take_refusal)
        self.blocked = False  # stopped short: targets where gravity does not hold are not taken
        self.braking = False  # a target flipped behind the moving stream (set): braked to a stop, not sprung (M6)
        if crank is not None:
            crank.reset(self.x, self.v)
        kern.warm()

    def _refresh(self, t: float) -> None:
        """The budget at x, at most REFRESH s old while moving; past the edge
        of reach (the host holds the last reachable setpoint) the last one stands.
        Where gravity alone takes a drive's room (GravityLimit: a pose near a
        singular one, docs/impulse-singularity.md §5.4) the stream is refused
        there: the target goes back to the last pose a budget held at and the
        filter brakes to it on that budget, the same edge as reach's."""
        if self.local is not None and (t - self.since < REFRESH or kern.is_still(self.x, self.v, self.target)):
            return
        try:
            local = self.budget.at(self.x)
        except GravityLimit as e:
            if self.local is None:
                raise
            self.target, self.since, self.blocked = self.good.copy(), t, True
            self.refused = f"stopped short: {e}"
            return
        if local is not None and not self.blocked:  # blocked: braking on, maybe through the limit and out past it
            self.good = self.x.copy()  # (−70 → −74.5 mm on x at 350 mm/s): back to this side, not that one
        self.local = local or self.local
        if self.local is None:
            raise ValueError(f"stream filter: no budget at {self.x.tolist()}")
        self.since = t

    def take_refusal(self) -> str | None:
        """Why the stream last stopped short (once), else None."""
        out, self.refused = self.refused, None
        return out

    def _step(self, y: np.ndarray, dt: float) -> np.ndarray:
        """x, v one step on (the kernel), the pose."""
        nx, nv = np.empty(6), np.empty(6)
        kern.step(self.x, self.v, self.target, self._packed[1], y, self.budget.W, self.budget.C, self.budget.a_crank,
                  self.omega ** 2, 2 * self.omega, dt, nx, nv, self._scratch, self.braking)
        self.x, self.v = nx, nv
        return nx.copy()

    def at(self, t: float) -> np.ndarray:
        """Advance the shaped setpoint to host time t (s); the pose."""
        # a long gap (e.g. after a planned move held the setpoint) is not one
        # explicit-Euler step: the filter is at rest there anyway
        dt = 0.0 if self.last is None else min(max(0.0, t - self.last), MAX_DT)
        self.last = t if self.last is None else max(self.last, t)  # a clock going back integrates nothing twice
        self._refresh(self.last)
        L = self.local
        assert L is not None  # _refresh raises where it has none
        if self._packed[0] is not L:
            self._packed = (L, kern.pack(L.J, L.A, L.VA, L.V, L.room))
        x0, v0 = self.x, self.v
        x = self._step(L.y, dt)
        if self.crank is not None:
            self.x, self.v = self.crank.fit(x0, v0, self.x, self.v, dt)
            x = self.x.copy()
        if self.braking and not self.moving():  # stopped: the spring takes over from rest
            self.braking = False
        return x

    def set(self, pose) -> None:
        """The latest command from the UI (stopped short of a gravity limit: taken only where gravity holds)."""
        pose = np.array(pose, float)
        if self.blocked and self.holds is not None and not self.holds(pose):
            return
        if self.moving() and float(self.v @ (pose - self.x)) < 0:  # a flip: the new target is behind the stream's motion
            self.braking = True
        self.blocked, self.target = False, pose

    def reset(self, pose, vel=None) -> None:
        """Take over at a pose and velocity (pose units/s), aiming there: a
        planned move handing over at its end (at rest) or cut short by a new stream."""
        self.x = np.array(pose, float)
        self.v = np.zeros(6) if vel is None else np.array(vel, float)
        self.target, self.good, self.blocked, self.braking = self.x.copy(), self.x.copy(), False, False
        self.last, self.since = None, -np.inf
        if self.crank is not None:
            self.crank.reset(self.x, self.v)

    def moving(self) -> bool:
        """Still on its way (faster than 1 µm/s or 0.001°/s on some axis)."""
        return bool((np.abs(self.v) > MOVING).any())
