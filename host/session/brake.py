"""A stop the drives can follow (#347): the host leaves whatever was driving it by braking from the command's own velocity to rest, then
holds there. Hold(setpoint) at once dropped the command's speed to 0 in one tick, a crank acceleration of v / tick (15 deg/s in 1.25 ms
is 12,000 deg/s²): over the cap, so the runtime guard (AccelGuard, now rtcore sp2-core safety/accel.rs) killed the host on every Stop during motion, and
the drives were asked to stop faster than the transmission holds (slips from 6,000 deg/s²).

The brake: the pose goes on along the command's last velocity u0 (pose units per s), slowing at a constant rate to rest over T,
x(s) = x0 + u0·(s − s²/2T), then stays at x0 + u0·T/2. The cranks follow it at q̇0·(1 − s/T): their deceleration is q̇0 / T (the IK's
curvature over the short way adds second-order terms, held by the share below). T = max|q̇0| / (BRAKE_SHARE · A_LIM): 3.7 ms at 15
deg/s, 63 ms at 250 deg/s (the vmax a plan may take). The way it leaves the path it was on is q̇0·T/2 in crank angle: 0.03 deg at 15
deg/s, 7.8 deg at 250 (a stop cannot be shorter than the cap allows; slowing along the old path instead has no bound: that path may itself
accelerate at the full plan room while the brake slows it)."""

from __future__ import annotations

import numpy as np

from host.safety.accel import A_LIM
from host.session.host import Hold

BRAKE_SHARE = (
    0.8  # of A_LIM the brake's own deceleration takes; the rest is the curvature's and the trim's (A_TRIM) room
)
STILL = 0.05  # deg/s: a crank slower than this is at rest (no brake: a Hold)


class Brake(Hold):
    """Hold's kind (every check that asks "is the host driving?" reads it as held, so a second Stop does not restart it): from (t0, x0) at
    velocity u0 to rest over T, then the pose it came to (`target`)."""

    frame = None  # (takes no camera frames)

    def __init__(self, x0, u0, T: float, t0: float, label: str = "idle"):
        self.x0 = np.array(x0, float)
        self.u0 = np.array(u0, float)
        self.T = float(T)
        self.t0 = float(t0)
        super().__init__(self.x0 + self.u0 * self.T / 2, label)

    def pose(self, t: float, host) -> np.ndarray:
        s = min(max(t - self.t0, 0.0), self.T)
        return self.x0 + self.u0 * (s - s * s / (2 * self.T))


def stop_mode(host, label: str | None = None) -> Hold:
    """The mode a host is left in when what drives it stops: a Brake from its last two ticks (the command's velocity between them), a Hold when it is
    still, and the hold already in when it is one, a brake under way included (a second stop does not move its end). A host in Hold has no
    command velocity: its last two ticks may be the step from the command to the hold (the runner's Hold at the measured pose,
    host/served/rtrun.py `_abandon`), and braking along that step left the move's path by tens of mm (#1479). `label`: the session mode the
    hold says ("idle", or a run's: a finished move still says move); None: the label of the mode it replaces."""
    label = host.mode.label if label is None else label
    if isinstance(host.mode, Brake):
        host.mode.label = label
        return host.mode
    if isinstance(host.mode, Hold):
        return Hold(host.mode.target, label)
    if len(host.ticks) < 2:
        return Hold(host.setpoint, label)
    (t0, x0), (t1, x1) = host.ticks[-2], host.ticks[-1]
    dt = t1 - t0
    if not dt > 0:
        return Hold(host.setpoint, label)
    (q0, ok0), (q1, ok1) = (host.ik.reach(np.asarray(x, float), host.q) for x in (x0, x1))
    if not (ok0.all() and ok1.all()):
        return Hold(host.setpoint, label)
    speed = float(np.abs(np.degrees(q1 - q0)).max() / dt)  # deg/s, the fastest crank between the two
    if not speed > STILL:  # (and a NaN: held)
        return Hold(host.setpoint, label)
    return Brake(x1, (np.asarray(x1, float) - np.asarray(x0, float)) / dt, speed / (BRAKE_SHARE * A_LIM), t1, label)
