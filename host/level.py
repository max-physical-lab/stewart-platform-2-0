"""The host's trim ramp (crank rad; mm, deg).

The calibrated zero error (ident/, `Host.cal`) is the crank offset the host corrects by (host/host.py Host.trim: reads + trim,
sends − trim, the angles sent closing on a pose); `ramp` moves the host's trim toward it at RAMP
rad/s per crank while the machine is driven (host/host.py `_retrim`).
"""

from __future__ import annotations

import numpy as np

RAMP = 0.05  # rad/s per crank: the trim's change (a 1.5° tilt's ~0.03 rad in ~0.6 s)


def ramp(cur, want, dt: float):
    """cur moved toward want (None: zero) by at most RAMP·dt per crank; None once both are zero."""
    if cur is None and want is None:
        return None
    c = np.zeros_like(want) if cur is None else np.asarray(cur, float)
    w = np.zeros_like(c) if want is None else np.asarray(want, float)
    out = c + np.clip(w - c, -RAMP * dt, RAMP * dt)
    return None if want is None and not out.any() else out
