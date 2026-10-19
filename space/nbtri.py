"""Closest points of two triangles (Ericson, Real-Time Collision Detection
5.1.5 and 5.1.9): the least of the nine edge pairs and the six corners
against the other face — their distance where they do not cross. The
direction between them is the slab axis of two leaves (space/nbtree.py);
where they cross it is only some axis, which a slab may take as well
(any axis bounds the distance from below)."""

from __future__ import annotations

import math

import numpy as np

from source.jitcache import fresh

from .ik import njit
from .nbgeom import _dot

fresh(__file__)  # cached kernels keyed to every source they inline (source/jitcache.py)


@njit(inline="always")
def _clamp(x):
    return min(1.0, max(0.0, x))


@njit()
def seg_seg(p1, q1, p2, q2, c1, c2):
    """Closest points of segments p1q1 and p2q2 -> c1, c2 (filled), squared distance."""
    d1, d2, r = q1 - p1, q2 - p2, p1 - p2
    a, e, f = _dot(d1, d1), _dot(d2, d2), _dot(d2, r)
    if a <= 1e-18 and e <= 1e-18:
        s = t = 0.0
    elif a <= 1e-18:
        s, t = 0.0, _clamp(f / e)
    else:
        c = _dot(d1, r)
        if e <= 1e-18:
            t, s = 0.0, _clamp(-c / a)
        else:
            b = _dot(d1, d2)
            den = a * e - b * b
            s = _clamp((b * f - c * e) / den) if den > 1e-18 else 0.0
            t = (b * s + f) / e
            if t < 0:
                t, s = 0.0, _clamp(-c / a)
            elif t > 1:
                t, s = 1.0, _clamp((b - c) / a)
    c1[:] = p1 + s * d1
    c2[:] = p2 + t * d2
    g = c1 - c2
    return _dot(g, g)


@njit()
def pt_tri(p, a, b, c, out):
    """The point of triangle abc closest to p -> out (filled), squared distance."""
    ab, ac, ap = b - a, c - a, p - a
    d1, d2 = _dot(ab, ap), _dot(ac, ap)
    if d1 <= 0 and d2 <= 0:
        out[:] = a
    else:
        bp = p - b
        d3, d4 = _dot(ab, bp), _dot(ac, bp)
        cp = p - c
        d5, d6 = _dot(ab, cp), _dot(ac, cp)
        va, vb, vc = d3 * d6 - d5 * d4, d5 * d2 - d1 * d6, d1 * d4 - d3 * d2
        if d3 >= 0 and d4 <= d3:
            out[:] = b
        elif vc <= 0 and d1 >= 0 and d3 <= 0:
            out[:] = a + d1 / (d1 - d3) * ab
        elif d6 >= 0 and d5 <= d6:
            out[:] = c
        elif vb <= 0 and d2 >= 0 and d6 <= 0:
            out[:] = a + d2 / (d2 - d6) * ac
        elif va <= 0 and d4 - d3 >= 0 and d5 - d6 >= 0:
            out[:] = b + (d4 - d3) / ((d4 - d3) + (d5 - d6)) * (c - b)
        else:
            den = 1.0 / (va + vb + vc)
            out[:] = a + ab * (vb * den) + ac * (vc * den)
    g = p - out
    return _dot(g, g)


@njit()
def tri_tri(A, B, n):
    """Triangles A, B (3×3 rows) -> the unit direction from B's closest
    point to A's (n, filled); False where they touch."""
    best, x, y, pa, pb = math.inf, np.empty(3), np.empty(3), np.empty(3), np.empty(3)
    for i in range(3):
        for j in range(3):
            d = seg_seg(A[i], A[(i + 1) % 3], B[j], B[(j + 1) % 3], x, y)
            if d < best:
                best = d
                pa[:] = x
                pb[:] = y
    for i in range(3):
        d = pt_tri(A[i], B[0], B[1], B[2], y)
        if d < best:
            best = d
            pa[:] = A[i]
            pb[:] = y
        d = pt_tri(B[i], A[0], A[1], A[2], x)
        if d < best:
            best = d
            pa[:] = x
            pb[:] = B[i]
    m = math.sqrt(best)
    if m < 1e-9:
        return False
    for q in range(3):
        n[q] = (pa[q] - pb[q]) / m
    return True
