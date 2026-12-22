"""Streaming setpoint shaping on the host: the user's slider pose arrives at
UI rate (~60 Hz, jittery, in steps); the host turns it into a smooth pose at
the runner's tick (200 Hz, host/served/rtrun.py)
before the daemon. Per axis a critically damped second-order
filter pulls toward the target,
    a = ωn²(r − x) − 2ωn·v,
and the step is held to what the drives can follow, in joint space on the
actual motion (host/rules/streambudget.py StreamBudget, at the setpoint's own pose,
refreshed every REFRESH s while it moves): the whole acceleration vector is
scaled so no leg's motor acceleration exceeds its room, at the peak of the
drives' answer to a step to it (Local.peak: the servo's catch-up overshoots
the steady A·a 1.38–1.67×, coupled through the legs' inertia), then the whole
velocity so no crank rate (J·v) exceeds W, then the step that made, again
(capping turns v). Uniform scaling keeps the direction, so a single axis
gets the full budget and several share it. Not covered: a step on top of
one still ringing, worst a reversal at full acceleration (a 2·room jump:
≤ (2κ − 1)/κ = 1.29 room, 1.18 measured on a yaw target flipped mid-way at W 616 RPM),
paid from the chatter half and TORQUE_SHARE. A flip (a target set behind the moving
stream, StreamFilter.set) is braked instead: v to a stop at the room on the moving legs,
never through zero, then the spring from rest. The spring alone caps its command on the
largest leg, so a sideways flip leaves the reversing leg a weak brake and it runs on.
Taken over faster than W (a planned move cut short: its peak is past W), the
filter first brakes along v until the crank rates are back within W, never
a jump in speed: as hard as the room left by the extra chatter, (over − 1)·C,
allows (at least BRAKE_MIN of it), so the brake firms up as it slows.
The spring does not pull toward the latest target (`goal`) as a step: the targets are played back a spacing late as a polyline
(`target`, host/rules/playout.py: #390, a step of Δr jumps the acceleration by ωn²·Δr and the page's staircase ripples as ωn²).
ωn sets how quickly a held target is reached (≈ 6.6/ωn s to 1 % on a free step: 132 ms at 50, 83 at 80; tests/test_stream_omega.py).
A step too large for the room to follow linearly is approached at the speed
the room can stop, √(2A·|e|) (setpoint_kernel.shape_accel, ArduPilot's
sqrt_controller), so a raised ωn never runs past a large step.

The step's arithmetic is host/rules/setpoint_kernel.py (numba, bit for bit what numpy
computed there: 55 → 6 µs a tick at 800 Hz, 44 → 5 ms of every sim second); this
file keeps the clock, the budget refresh (StreamBudget.at, ~315 µs every REFRESH:
now most of the filter's cost) and the state.
"""

from __future__ import annotations

import math

import numpy as np

from host.rules import setpoint_kernel as kern
from host.rules import streamband
from host.rules.playout import HOLD_MAX, Playout
from host.safety.accel import CrankCap
from host.rules.streamparts import Budget, GravityLimit, Local

from host.rules.setpoint_kernel import BRAKE_MIN, MOVING, SNAP  # noqa: F401 (BRAKE_MIN, SNAP re-exported: the filter's constants)

OMEGA = (
    streamband.OMEGA
)  # rad/s: the default bandwidth (host/rules/streamband.py: its derivation, the range a client may set)
# s: the longest gap a tick integrates. A stalled tick is integrated in substeps (at) up to this: the filter's time stays the tick's, so the
# commanded crank's velocity is the one the runtime guard reads (host/safety/accel.py AccelGuard). Held to 10 ms, a tick 15 ms late while
# streaming read as a velocity jump the guard stopped the host on: 5,064-5,826 deg/s² at ωn 50 (#393). Past 250 ms of silence the G474
# holds by itself (firmware/g474/core/fw_cfg.h FW_USB_QUIET): the stream is over there anyway.
MAX_DT = 0.25
# s of host time between budget evaluations while moving (a dynamics model,
# ~1 ms): the crank rates overrun W by the change of J in between, measured
# 2 % at 8 ms on a fast stream at x = ±25 mm (W 458 RPM; slower W, less)
REFRESH = 8e-3


class StreamFilter:
    def __init__(
        self,
        budget: Budget,
        start=None,
        omega: float = OMEGA,
        holds=None,
        crank: CrankCap | None = None,
        hold: float = HOLD_MAX,
    ):
        """holds(pose) -> bool: gravity leaves the drives room there (StreamBudget.holds on a model of its
        own): after a refusal a new target is taken only where it holds (None: every one). hold: the playout's longest delay (s,
        host/rules/playout.py HOLD_MAX; 0: every target a step, as before #390). crank: each step read as
        the runtime guard reads the commanded crank, and scaled back within the cap (host/safety/accel.py; None: J = I, the kernel's is exact)."""
        self.budget = budget
        self.omega = omega
        self.holds = holds
        self.crank = crank
        self.x, self.v = np.zeros(6) if start is None else np.array(start, float), np.zeros(6)
        self.target = self.x.copy()  # what the spring pulls toward now: the targets played back (set, _aim)
        self.goal = self.x.copy()  # the latest target taken
        self.play = Playout(hold)
        self.last: float | None = None
        self.local: Local | None = None
        self.since = -np.inf
        self._packed: tuple[Local | None, np.ndarray] = (None, np.zeros(kern.PACK))  # the local's pack, for the kernel
        self._scratch = np.empty(kern.SCRATCH)
        self.good = self.x.copy()  # the last pose its budget held at (where a refused stream stops)
        self.refused: str | None = None  # why it stopped short (a gravity limit), till taken (take_refusal)
        self.blocked = False  # stopped short: targets where gravity does not hold are not taken
        self.braking = False  # a target flipped behind the moving stream (set): braked to a stop, not sprung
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
            self.goal = self.target
            self.play.clear()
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

    def _aim(self, t: float, h: float) -> None:
        """The spring's target at host time t, a step of h s on: the targets played back (host/rules/playout.py)."""
        if (aim := self.play.at(t, h)) is not None:
            self.target = aim

    def _step(self, y: np.ndarray, dt: float) -> np.ndarray:
        """x, v one step on (the kernel), the pose."""
        nx, nv = np.empty(6), np.empty(6)
        kern.step(
            self.x,
            self.v,
            self.target,
            self._packed[1],
            y,
            self.budget.W,
            self.budget.C,
            self.budget.a_crank,
            self.omega**2,
            2 * self.omega,
            dt,
            nx,
            nv,
            self._scratch,
            self.braking,
        )
        self.x, self.v = nx, nv
        return nx.copy()

    def at(self, t: float) -> np.ndarray:
        """Advance the shaped setpoint to host time t (s); the pose."""
        real = 0.0 if self.last is None else max(0.0, t - self.last)
        dt = min(real, MAX_DT)
        self.last = t if self.last is None else max(self.last, t)  # a clock going back integrates nothing twice
        x0, v0, x = self.x, self.v, self.x.copy()
        # a step spans at most H_MAX/ωn, past which it would ring (streamband.py): a late tick (up to MAX_DT of it) is integrated in as many substeps,
        # and the crank cap reads the whole tick, as the guard does (a step shortened instead read 22,873 deg/s² at ωn 224 after one tick
        # 3 ms late, #390). Each substep refreshes the budget as a tick does (at its end's time: one substep, the tick's own), so a long
        # stall is not walked on the J it started at
        n = max(1, math.ceil(dt * self.omega / streamband.H_MAX - 1e-9))
        for k in range(1, n + 1):
            # the playout's clock is the host's, MAX_DT or not: held to it, a 1 s stall left the targets played 0.7-1 s late, caught up at WARP
            self._aim(
                self.last - real + k * real / n, real / n
            )  # (before the refresh: a gravity refusal there takes the target over)
            self._refresh(self.last - dt + k * dt / n)
            L = self.local
            assert L is not None  # _refresh raises where it has none
            if self._packed[0] is not L:
                self._packed = (L, kern.pack(L.J, L.A, L.VA, L.V, L.room))
            x = self._step(L.y, dt / n)
        if self.crank is not None:
            self.x, self.v = self.crank.fit(x0, v0, self.x, self.v, dt)
            x = self.x.copy()
        if self.braking and not self.moving():  # stopped: the spring takes over from rest
            self.braking = False
        return x

    def set(self, pose) -> None:
        """The latest command from the UI (stopped short of a gravity limit: taken only where gravity holds), played back a spacing late
        (host/rules/playout.py; at once before the first tick: there is no clock yet, or with hold 0). The same target again is no new one."""
        pose = np.array(pose, float)
        if self.blocked and self.holds is not None and not self.holds(pose):
            return
        if not self.blocked and np.array_equal(pose, self.goal):
            return
        if (
            self.moving() and float(self.v @ (pose - self.x)) < 0
        ):  # a flip: the new target is behind the stream's motion
            self.braking = True
        self.blocked, self.goal = False, pose
        if self.last is None or self.play.hold <= 0:
            self.target = pose
            self.play.clear()
        else:
            self.play.take(self.last, pose, self.target)

    def reset(self, pose, vel=None) -> None:
        """Take over at a pose and velocity (pose units/s), aiming there: a
        planned move handing over at its end (at rest) or cut short by a new stream."""
        self.x = np.array(pose, float)
        self.v = np.zeros(6) if vel is None else np.array(vel, float)
        self.target = self.x.copy()
        self.good = self.x.copy()
        self.blocked = False
        self.braking = False
        self.goal, self.play = self.target, Playout(self.play.hold)
        self.last, self.since = None, -np.inf
        if self.crank is not None:
            self.crank.reset(self.x, self.v)

    def moving(self) -> bool:
        """Still on its way (faster than 1 µm/s or 0.001°/s on some axis)."""
        return bool((np.abs(self.v) > MOVING).any())
