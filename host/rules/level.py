"""The host's trim ramp (crank rad; mm, deg).

The calibrated zero error (ident/, `Host.cal`) is the crank offset the host corrects by (host/session/host.py Host.trim: reads + trim,
sends − trim, the angles sent closing on a pose); `ramp` moves the host's trim toward it at RAMP
rad/s per crank while the machine is driven (host/session/host.py `_retrim`).
"""

from __future__ import annotations

import numpy as np

from host.safety.accel import A_TRIM

RAMP = 0.05  # rad/s per crank: the trim's speed (a 1.5° tilt's ~0.03 rad in ~0.6 s; a knocked leg's 18° in ~6 s)
RAMP_ACC = float(np.radians(A_TRIM))  # rad/s² per crank (1, 57 deg/s²): the trim's acceleration, its share of the cap (host/safety/accel.py
# A_TRIM; plans get A_PLAN, the rest), so a trim under any mode's motion stays within the guard (11-30, real machine: a trim that started at full speed
# in one tick, stepped per tick rather than per second, read 8,015 deg/s² through the ticks' jitter and the host stopped)


def ramp(cur, want, dt: float, v=None):
    """cur moved toward want (None: zero) over dt s at most RAMP fast and RAMP_ACC quick, stopping on it (v: the trim's speed per crank,
    rad/s; None: at rest). -> (the trim, its speed); the trim None once both are zero."""
    if cur is None and want is None:
        return None, None
    c = np.zeros_like(want) if cur is None else np.asarray(cur, float)
    w = np.zeros_like(c) if want is None else np.asarray(want, float)
    v0 = np.zeros_like(c) if v is None else np.asarray(v, float)
    err = w - c
    a = RAMP_ACC * dt
    # the fastest speed that still stops on it, a step early (on the bare curve the discrete braking lags it and arrives 7× too fast)
    stop = np.sign(err) * np.minimum(RAMP, np.maximum(np.sqrt(2 * RAMP_ACC * np.abs(err)) - a, 0.0))
    v1 = v0 + np.clip(stop - v0, -a, a)
    out = c + v1 * dt
    # on the target this step, at rest: reached, or within a step's worth of creeping (the early stop's own remainder)
    over = ((v1 * dt - err) * np.sign(err) >= 0) | ((np.abs(err) <= a * dt) & (np.abs(v1) <= a))
    out, v1 = np.where(over, w, out), np.where(over, 0.0, v1)
    return (None if want is None and not out.any() else out), v1
