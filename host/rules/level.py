"""The host's trim ramp (crank rad; mm, deg).

The calibrated zero error (ident/, `Host.cal`) is the crank offset the host corrects by (host/session/host.py Host.trim: reads + trim,
sends − trim, the angles sent closing on a pose); `ramp` moves the host's trim toward it at RAMP
rad/s per crank while the machine is driven (host/session/host.py `retrim`).
"""

from __future__ import annotations

import numpy as np

from host.safety.accel import A_TRIM

RAMP = 0.05  # rad/s per crank: the trim's speed (a 1.5° tilt's ~0.03 rad in ~0.6 s; a knocked leg's 18° in ~6 s)
RAMP_ACC = float(
    np.radians(A_TRIM)
)  # rad/s² per crank (1, 57 deg/s²): the trim's acceleration, its share of the cap (host/safety/accel.py
# A_TRIM; plans get A_PLAN, the rest), so a trim under any mode's motion stays within the guard (11-30, real machine: a trim that started at full speed
# in one tick, stepped per tick rather than per second, read 8,015 deg/s² through the ticks' jitter and the host stopped)

# s: the longest span one tick moves the trim by, the daemon's (rtcore/crates/sp2-core/src/tag_grid.rs FILTER_DT_MAX_S)
TICK_MAX_S = 0.025


def tick_s(t: float, last: float | None, rate: float) -> float:
    """The span (s) a tick at t moves the trim by: the time since the last tick (None: the first, a period of `rate`), at most TICK_MAX_S
    (a stall is not a leap)."""
    return 1 / rate if last is None else min(max(t - last, 0.0), TICK_MAX_S)


def ramp(cur, want, dt: float, v=None):
    """cur moved toward want (None: zero) over dt s at most RAMP fast and RAMP_ACC quick, stopping on it (v: the trim's speed per crank,
    rad/s; None: at rest). -> (the trim, its speed); the trim None once target, trim and speed are zero."""
    if cur is None and want is None:
        return None, None
    if dt <= 0:
        return cur, v
    if cur is not None and want is not None and (v is None or not np.any(v)):
        w = np.asarray(want, float)
        if np.isfinite(w).all() and np.array_equal(
            cur, w
        ):  # on the target at rest (a held trim, every tick): the step below returns the target
            return w.copy(), np.zeros_like(
                w
            )  # and zero speed, bit for bit (err 0: over holds); the 14 small arrays it builds are not needed
    like = want if cur is None else cur
    c, w, v0 = (np.zeros_like(like) if x is None else np.asarray(x, float) for x in (cur, want, v))
    err, a = w - c, RAMP_ACC * dt
    # the fastest speed that still stops on it, a step early (on the bare curve the discrete braking lags it and arrives 7× too fast)
    stop = np.copysign(np.clip(np.sqrt(2 * RAMP_ACC * np.abs(err)) - a, 0.0, RAMP), err)
    # the speed that ends this step on the target: taken where it is within `a` of the speed it has and of rest, the next step's (#1954)
    land = err / dt
    lands = (np.abs(land) <= a) & (np.abs(land - v0) <= a)
    v1 = np.where(lands, land, v0 + np.clip(stop - v0, -a, a))
    out = np.where(lands, w, c + v1 * dt)
    return (None if want is None and not np.any((out, v1)) else out), v1


def settle(cur, dt: float, v=None):
    """A frozen trim (a Stop's) brought to rest: its speed v (rad/s per crank; None: at rest) taken off at RAMP_ACC, the trim moved by
    what it still has. -> (the trim, its speed; None once at rest). A freeze that set the speed to 0 at once was a step of up to RAMP in
    one tick, 2,300 deg/s² at 800 Hz, on top of the Stop's own brake: a Stop in the brown script on SIM read 6,020 deg/s² and the guard
    killed the host (2026-12-05, #347). At RAMP it is at rest in 50 ms, 0.07° on."""
    if cur is None or v is None:
        return cur, None
    v0 = np.asarray(v, float)
    a = RAMP_ACC * dt
    v1 = v0 - np.clip(v0, -a, a)
    out = np.asarray(cur, float) + v1 * dt
    return out, (v1 if v1.any() else None)
