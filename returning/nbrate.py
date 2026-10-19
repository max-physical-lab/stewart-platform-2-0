"""returning/limits.py Rates.use compiled: the trilinear table read and the largest crank rate, per sample
(numpy's eight-corner sum cost ~1 ms a call whatever the size, six calls a plan)."""

from __future__ import annotations

import math

import numpy as np

from source.jitcache import fresh
from space.nbjit import njit

fresh(__file__)


@njit()
def use(D, g0, gd, gn, a, b, s, da, db, ds, rate):
    """D (Φ, Θ, S, 3, 6) on grids (g0, gd, gn: start, step, count of φ (wrapping), θ, s); flat samples ->
    max |dq/da·ȧ + dq/db·ḃ + dq/ds·ṡ| / rate (NaN off the grid or where a corner is NaN)."""
    n = a.shape[0]
    out = np.empty(n)
    for m in range(n):
        phi = math.degrees(math.atan2(b[m], a[m])) % 360.0
        th = math.hypot(a[m], b[m])
        x = ((phi - g0[0]) / gd[0], (th - g0[1]) / gd[1], (s[m] - g0[2]) / gd[2])
        if not (0.0 <= x[1] <= gn[1] - 1 and 0.0 <= x[2] <= gn[2] - 1):
            out[m] = np.nan
            continue
        i0 = int(math.floor(x[0]))
        j0 = min(int(math.floor(x[1])), gn[1] - 2)
        k0 = min(int(math.floor(x[2])), gn[2] - 2)
        wi, wj, wk = x[0] - i0, x[1] - j0, x[2] - k0
        q = np.zeros(6)
        for di in range(2):
            fi = wi if di else 1.0 - wi
            ii = (i0 + di) % gn[0]
            for dj in range(2):
                fj = wj if dj else 1.0 - wj
                for dk in range(2):
                    f = fi * fj * (wk if dk else 1.0 - wk)
                    for c in range(6):
                        q[c] += f * (D[ii, j0 + dj, k0 + dk, 0, c] * da[m] + D[ii, j0 + dj, k0 + dk, 1, c] * db[m]
                                     + D[ii, j0 + dj, k0 + dk, 2, c] * ds[m])
        worst = 0.0
        for c in range(6):
            v = abs(q[c])
            if v != v:
                worst = np.nan
                break
            worst = max(worst, v)
        out[m] = worst / rate
    return out
