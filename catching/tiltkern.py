"""catching/tiltcap.py's envelope g, compiled: g(x, φ) = min over cells c and push sectors s of
(m_cs + slope·dist(x, c) + slope_phi·dist(φ, s)), the table's edge a cell of cap 0, never above REACH.

One pose a call (`env1`) or a batch (`envs`). Only cells within reach/slope of the pose can bind (past it slope·dist ≥
REACH), and a cell whose distance alone is past the best so far cannot: both skipped, the result the same as the
unpruned minimum. `many`: toward any push (the cells' least sector, no azimuth term): the glide's Balance tilts any way."""

from __future__ import annotations

import numpy as np

from source.jitcache import fresh
from space.nbjit import njit

fresh(__file__)


@njit()
def env1(z, d, az, phi, zs, ds, M, S, step, hz, hd, slope, slope_phi, reach, many):
    """g at one pose: z, d = hypot(x, y) mm, az deg in [0, 360), phi rad (the push azimuth); zs, ds the table's nodes,
    M its cells (z × az × d × sector; one sector when `many`), S the sectors, step deg an azimuth cell, hz, hd mm the
    least spacing of zs and ds."""
    nz, na, nd = zs.shape[0], M.shape[1], ds.shape[0]
    edge = min(min(z - zs[0], zs[nz - 1] - z), ds[nd - 1] - d)
    if edge <= 0.0:
        return 0.0
    best = min(reach, slope * edge)
    rng = reach / slope  # (mm: past it a cell cannot bind)
    iz0 = min(max(np.searchsorted(zs, z) - 1, 0), nz - 2)
    kd0 = min(max(np.searchsorted(ds, d, side="right") - 1, 0), nd - 2)
    nzw = int(np.ceil(rng / hz)) + 1  # (hz, hd: the least node spacings)
    ndw = int(np.ceil(rng / hd)) + 1
    nw = na // 2 if d < rng else min(na // 2, int(np.ceil(np.degrees(np.arcsin(min(1.0, rng / d))) / step)))
    j0 = int(np.floor(az / step))
    w = 2.0 * np.pi / S
    s0 = int(np.floor(phi / w))
    for a in range(max(iz0 - nzw, 0), min(iz0 + nzw, nz - 2) + 1):
        gz = max(max(zs[a] - z, z - zs[a + 1]), 0.0)
        if slope * gz >= best:
            continue
        for k in range(max(kd0 - ndw, 0), min(kd0 + ndw, nd - 2) + 1):
            gd = max(max(ds[k] - d, d - ds[k + 1]), 0.0)
            if slope * np.hypot(gz, gd) >= best:
                continue
            for b in range(-nw, nw + 1):
                j = (j0 + b) % na
                off = (az - j * step) % 360.0  # the cone [a_j, a_j + step]: 0 inside, else the nearer border
                delta = 0.0 if off <= step else min(off - step, 360.0 - off)
                gaz = d * np.sin(np.radians(delta)) if delta < 90.0 else d
                base = slope * np.hypot(gz, max(gd, gaz))
                if base >= best:
                    continue
                if many:
                    best = min(best, M[a, j, k, 0] + base)
                    continue
                for q in range(-1, 2):  # the sector and its two neighbours (0.4 · 45° > 8°: the rest cannot bind)
                    off_s = np.degrees(phi - (s0 + q) * w)
                    dphi = 0.0 if 0.0 <= off_s <= np.degrees(w) else min(abs(off_s), abs(off_s - np.degrees(w)))
                    best = min(best, M[a, j, k, (s0 + q) % S] + base + slope_phi * dphi)
    return best


@njit()
def envs(z, d, az, phi, zs, ds, M, S, step, hz, hd, slope, slope_phi, reach, many):
    """g at each pose, never above its reach (an array: the least that matters there, the cells past it skipped)."""
    out = np.empty(z.shape[0])
    for i in range(z.shape[0]):
        out[i] = env1(z[i], d[i], az[i], phi[i], zs, ds, M, S, step, hz, hd, slope, slope_phi, reach[i], many)
    return out
