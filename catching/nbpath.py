"""catching/traj.py's Path sampled and checked compiled (Path.span, oracle.within).

Bit for bit the numpy code they replaced: Seg.at's Horner forms in the same
order, no fastmath; the times are numpy's arange (made by the caller). A
path's segments are contiguous and their t1 strictly increase, so each one
covers a run of the (increasing) times: the masks' result, one pass."""

from __future__ import annotations

import numpy as np

from source.jitcache import fresh
from space.nbjit import njit

from .nbmeet import interp

fresh(__file__)


@njit(inline="always")
def _at(c, tau, d):
    if d == 0:
        return c[0] + tau * (c[1] + tau * (c[2] + tau * (c[3] + tau * (c[4] + tau * c[5]))))
    if d == 1:
        return c[1] + tau * (2 * c[2] + tau * (3 * c[3] + tau * (4 * c[4] + tau * 5 * c[5])))
    return 2 * c[2] + tau * (6 * c[3] + tau * (12 * c[4] + tau * 20 * c[5]))


@njit()
def span(t, s0, s1, C, z, v, t_end):
    """(3, T) z, v, acc at times t of segments (s0, s1, C (n, 6)), then cruising from (z, v) at t_end."""
    out = np.empty((3, t.shape[0]))
    i = 0
    for j in range(s0.shape[0]):
        while i < t.shape[0] and t[i] <= s1[j]:
            tau = t[i] - s0[j]
            for d in range(3):
                out[d, i] = _at(C[j], tau, d)
            i += 1
    while i < t.shape[0]:
        out[0, i], out[1, i], out[2, i] = z + v * (t[i] - t_end), v, 0.0
        i += 1
    return out


@njit()
def within(t, s0, s1, C, z, v, t_end, z_min, z_max, zg, vg, a_max):
    """span's samples all keep z_min ≤ z ≤ z_max, |v| ≤ 1.01·V(z) + 1, |a| ≤ a_max (oracle.within)."""
    i = 0
    for j in range(s0.shape[0] + 1):
        while i < t.shape[0] and (j == s0.shape[0] or t[i] <= s1[j]):
            if j < s0.shape[0]:
                tau = t[i] - s0[j]
                zz, vv, aa = _at(C[j], tau, 0), _at(C[j], tau, 1), _at(C[j], tau, 2)
            else:
                zz, vv, aa = z + v * (t[i] - t_end), v, 0.0
            if not (z_min <= zz <= z_max and abs(vv) <= 1.01 * interp(zz, zg, vg, 0.0, 0.0) + 1 and abs(aa) <= a_max):
                return False
            i += 1
    return True
