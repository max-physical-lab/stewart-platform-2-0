"""Where a ball at rest begins to fall: the one statistic of host/tiltlearn.py (the serve's fall for the tilt's read) and
host/wallrest.py (the rally filter's rest state), a pure function of a vertical coordinate's frames."""

from __future__ import annotations

import numpy as np

from .camtilt import G_MM

ONSET_CHI2 = 30.0  # the Δχ² a fall must win over a ball that never fell: no-fall cost − the best fall-from-j cost of the
# weighted least squares (z = z0 − ½G·max(t − t_j, 0)², the search over j included). One-sided, and signed by gravity: only
# a vertical coordinate that drops quadratically from its j on adds to it (a ball rising, or drifting sideways, adds
# nothing).


def fall_onset(t: np.ndarray, z: np.ndarray, var: np.ndarray, n_min: int, chi2: float = ONSET_CHI2,
               jmax: int | None = None) -> int | None:
    """The first frame of the fall in frames (t s, z mm, var mm² of z; k of them), or None: for each j with `n_min`
    frames after it, the weighted least squares of z = z0 − ½G·max(t − t_j, 0)²; the best j wins when it is `chi2`
    better than a ball that never fell; `jmax`: only the onsets j ≤ jmax searched (a fall that began at the first sighting). (A ball already falling when first seen has no such corner: it gets a late j or
    None.) A variance not positive raises ValueError."""
    k = len(t)
    J = k - n_min + 1 if jmax is None else min(k - n_min, jmax) + 1
    if J < 1:
        return None
    if not np.all(var > 0.0):
        raise ValueError("onset: a frame's z variance not positive")
    w = 1.0 / var
    W = float(w.sum())
    z = z - float(w @ z) / W  # (the weighted mean out: the cost below is about the shape)
    dt = np.maximum(t[:, None] - t[None, :J], 0.0)
    Y = z[:, None] + 0.5 * G_MM * dt * dt
    S1 = w @ Y
    cost = w @ (Y * Y) - S1 * S1 / W
    j = int(np.argmin(cost))
    return j if float(w @ (z * z)) - float(cost[j]) > chi2 else None
