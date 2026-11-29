"""The host's trim ramp (crank rad; mm, deg).

The calibrated zero error (ident/, `Host.cal`) is the crank offset the host corrects by (host/host.py Host.trim: reads + trim,
sends − trim, the angles sent closing on a pose within SENT of the setpoint); `ramp` moves the host's trim toward it at RAMP
rad/s per crank while the machine is driven (host/host.py `_retrim`).
"""

from __future__ import annotations

import numpy as np

RAMP = 0.05  # rad/s per crank: the trim's change (a 1.5° tilt's ~0.03 rad in ~0.6 s)
SENT = (6.0, 4.0)  # mm, deg: the angles sent (q − trim) may put the plate's model this far off the setpoint (a
# ±1.5° zero error moves the workspace's extremes by ≤ 4.1 mm, 3.0°), else the trim is dropped


def ramp(cur, want, dt: float):
    """cur moved toward want (None: zero) by at most RAMP·dt per crank; None once both are zero."""
    if cur is None and want is None:
        return None
    c = np.zeros_like(want) if cur is None else np.asarray(cur, float)
    w = np.zeros_like(c) if want is None else np.asarray(want, float)
    out = c + np.clip(w - c, -RAMP * dt, RAMP * dt)
    return None if want is None and not out.any() else out
