"""The nearest triangle to each true point (twin/deflection.py covered),
exactly: every triangle of the face tried, those whose bounding sphere
cannot beat the best so far skipped (Ericson, Real-Time Collision Detection
5.1.5 for the point–triangle distance; a sliver: its edges, never nearer than
the triangle)."""

from __future__ import annotations

import math

import numpy as np
from numba import njit

from source.jitcache import fresh

fresh(__file__)  # cached kernels keyed to every source they inline (source/jitcache.py)

SLIVER = 1e-12  # sin² of the corner below which a triangle is read as its edges (the barycentric solve degrades)


@njit(cache=True, inline="always")
def _seg(px, py, pz, ax, ay, az, bx, by, bz):
    ux, uy, uz = bx - ax, by - ay, bz - az
    uu = ux * ux + uy * uy + uz * uz
    s = 0.0 if uu == 0 else min(1.0, max(0.0, ((px - ax) * ux + (py - ay) * uy + (pz - az) * uz) / uu))
    qx, qy, qz = px - ax - s * ux, py - ay - s * uy, pz - az - s * uz
    return math.sqrt(qx * qx + qy * qy + qz * qz)


@njit(cache=True, inline="always")
def _dist(px, py, pz, W, t):
    ax, ay, az = W[t, 0, 0], W[t, 0, 1], W[t, 0, 2]
    abx, aby, abz = W[t, 1, 0] - ax, W[t, 1, 1] - ay, W[t, 1, 2] - az
    acx, acy, acz = W[t, 2, 0] - ax, W[t, 2, 1] - ay, W[t, 2, 2] - az
    nx, ny, nz = aby * acz - abz * acy, abz * acx - abx * acz, abx * acy - aby * acx
    ab2, ac2 = abx * abx + aby * aby + abz * abz, acx * acx + acy * acy + acz * acz
    if nx * nx + ny * ny + nz * nz <= SLIVER * ab2 * ac2:  # (near) degenerate: its edges' nearest (≥ the true)
        bx, by, bz, cx, cy, cz = W[t, 1, 0], W[t, 1, 1], W[t, 1, 2], W[t, 2, 0], W[t, 2, 1], W[t, 2, 2]
        return min(
            _seg(px, py, pz, ax, ay, az, bx, by, bz),
            _seg(px, py, pz, ax, ay, az, cx, cy, cz),
            _seg(px, py, pz, bx, by, bz, cx, cy, cz),
        )
    apx, apy, apz = px - ax, py - ay, pz - az
    d1, d2 = abx * apx + aby * apy + abz * apz, acx * apx + acy * apy + acz * apz
    if d1 <= 0 and d2 <= 0:
        return math.sqrt(apx * apx + apy * apy + apz * apz)
    bpx, bpy, bpz = px - W[t, 1, 0], py - W[t, 1, 1], pz - W[t, 1, 2]
    d3, d4 = abx * bpx + aby * bpy + abz * bpz, acx * bpx + acy * bpy + acz * bpz
    if d3 >= 0 and d4 <= d3:
        return math.sqrt(bpx * bpx + bpy * bpy + bpz * bpz)
    vc = d1 * d4 - d3 * d2
    if vc <= 0 and d1 >= 0 and d3 <= 0:
        v = d1 / (d1 - d3)
        qx, qy, qz = apx - v * abx, apy - v * aby, apz - v * abz
        return math.sqrt(qx * qx + qy * qy + qz * qz)
    cpx, cpy, cpz = px - W[t, 2, 0], py - W[t, 2, 1], pz - W[t, 2, 2]
    d5, d6 = abx * cpx + aby * cpy + abz * cpz, acx * cpx + acy * cpy + acz * cpz
    if d6 >= 0 and d5 <= d6:
        return math.sqrt(cpx * cpx + cpy * cpy + cpz * cpz)
    vb = d5 * d2 - d1 * d6
    if vb <= 0 and d2 >= 0 and d6 <= 0:
        w = d2 / (d2 - d6)
        qx, qy, qz = apx - w * acx, apy - w * acy, apz - w * acz
        return math.sqrt(qx * qx + qy * qy + qz * qz)
    va = d3 * d6 - d5 * d4
    if va <= 0 and (d4 - d3) >= 0 and (d5 - d6) >= 0:
        w = (d4 - d3) / ((d4 - d3) + (d5 - d6))
        qx, qy, qz = (
            bpx - w * (W[t, 2, 0] - W[t, 1, 0]),
            bpy - w * (W[t, 2, 1] - W[t, 1, 1]),
            bpz - w * (W[t, 2, 2] - W[t, 1, 2]),
        )
        return math.sqrt(qx * qx + qy * qy + qz * qz)
    den = va + vb + vc
    v, w = vb / den, vc / den
    qx, qy, qz = apx - v * abx - w * acx, apy - v * aby - w * acy, apz - v * abz - w * acz
    return math.sqrt(qx * qx + qy * qy + qz * qz)


@njit(cache=True)
def nearest(Y, W, c, r, tri, dist):
    """Each point Y[i]'s nearest triangle of W (n×3×3; c, r: their bounding
    spheres) -> tri[i], dist[i]."""
    for i in range(len(Y)):
        px, py, pz = Y[i, 0], Y[i, 1], Y[i, 2]
        best, at = np.inf, -1
        for t in range(len(W)):
            ex, ey, ez = px - c[t, 0], py - c[t, 1], pz - c[t, 2]
            if math.sqrt(ex * ex + ey * ey + ez * ez) - r[t] >= best:
                continue
            d = _dist(px, py, pz, W, t)
            if d < best:
                best, at = d, t
        tri[i], dist[i] = at, best
