"""Compiled kernels of the two-joint clearance tables (space/clearance.py):
a pair's placement and its cell's Lipschitz radius for the build, and the
query the fast mesh test runs per pair (space/nbprobe.py first).

A table is a quadtree over [−π, π)² of its two joint angles: node n's
children are child[n] … child[n] + 3 (relative to the table's root), in the
order (a, b) low corner, (a, b + h), (a + h, b), (a + h, b + h); a leaf is
CLEAR (−2: no point of its cell is closer than the table's base) or SHORT (−1).
"""

from __future__ import annotations

import math

from source.jitcache import fresh

from .ik import njit
from .ik import rot_into

fresh(__file__)  # cached kernels keyed to every source they inline (source/jitcache.py)

TWO_PI = 2 * math.pi
CLEAR = -2  # space/clearance.py: a leaf whose whole cell clears its base (SHORT, -1: may not)


@njit(inline="always")
def _mul(A, B, R):
    for r in range(3):
        for c in range(3):
            R[r, c] = A[r, 0] * B[0, c] + A[r, 1] * B[1, c] + A[r, 2] * B[2, c]


@njit(inline="always")
def _app(A, x0, x1, x2, t0, t1, t2):
    """A·x + t (tuples)."""
    return (
        A[0, 0] * x0 + A[0, 1] * x1 + A[0, 2] * x2 + t0,
        A[1, 0] * x0 + A[1, 1] * x1 + A[1, 2] * x2 + t1,
        A[2, 0] * x0 + A[2, 1] * x1 + A[2, 2] * x2 + t2,
    )


@njit()
def place(C0R, C0t, pa, wa, sa, qa, C1R, C1t, pb, wb, sb, qb, C2R, C2t, Sa, Sb, M, R, t):
    """C0·Sa(sa·qa)·C1·Sb(sb·qb)·C2 -> R, t (filled; Sa, Sb, M scratch 3×3):
    x ↦ C0R·(Sa·(C1R·(Sb·(C2R·x + C2t − pb) + pb) + C1t − pa) + pa) + C0t."""
    rot_into(wa, sa * qa, Sa)
    rot_into(wb, sb * qb, Sb)
    _mul(Sb, C2R, M)
    _mul(C1R, M, R)
    _mul(Sa, R, M)
    _mul(C0R, M, R)
    y = _app(Sb, C2t[0] - pb[0], C2t[1] - pb[1], C2t[2] - pb[2], pb[0], pb[1], pb[2])
    y = _app(C1R, y[0], y[1], y[2], C1t[0] - pa[0], C1t[1] - pa[1], C1t[2] - pa[2])
    y = _app(Sa, y[0], y[1], y[2], pa[0], pa[1], pa[2])
    y = _app(C0R, y[0], y[1], y[2], C0t[0], C0t[1], C0t[2])
    t[0], t[1], t[2] = y


@njit()
def radius(X, pb, wb, sb, qb, C1R, C1t, pa, wa, Sb):
    """Most any point of X (k's hull in Sb's frame) lies from a's axis once
    turned by b (qb) and carried by C1 (Sb scratch)."""
    rot_into(wb, sb * qb, Sb)
    out = 0.0
    for j in range(len(X)):
        v = _app(Sb, X[j, 0] - pb[0], X[j, 1] - pb[1], X[j, 2] - pb[2], pb[0], pb[1], pb[2])
        w = _app(C1R, v[0], v[1], v[2], C1t[0] - pa[0], C1t[1] - pa[1], C1t[2] - pa[2])
        d = w[0] * wa[0] + w[1] * wa[1] + w[2] * wa[2]
        out = max(out, math.sqrt(max(0.0, w[0] * w[0] + w[1] * w[1] + w[2] * w[2] - d * d)))
    return out


@njit(inline="always")
def _wrap(q):
    return q - TWO_PI * math.floor((q + math.pi) / TWO_PI)


@njit()
def clear(root, child, qa, qb, ha, hb, sn, sa, sb, ss) -> bool:
    """Every cell of the table at `root` that meets the box [qa ± ha] × [qb ± hb]
    is CLEAR (sn, sa, sb, ss: a stack, ≥ 3·depth + 1)."""
    qa, qb = _wrap(qa), _wrap(qb)
    alo, ahi, blo, bhi = qa - ha, qa + ha, qb - hb, qb + hb
    if not (alo >= -math.pi and ahi <= math.pi and blo >= -math.pi and bhi <= math.pi):
        return False  # across the seam (or a NaN): no certificate
    sn[0], sa[0], sb[0], ss[0], top = root, -math.pi, -math.pi, TWO_PI, 1
    while top:
        top -= 1
        n, a0, b0, s = sn[top], sa[top], sb[top], ss[top]
        c = child[n]
        if c == CLEAR or a0 > ahi or a0 + s < alo or b0 > bhi or b0 + s < blo:
            continue
        if c < 0:
            return False
        h = s / 2
        for j in range(4):
            sn[top] = root + c + j
            sa[top] = a0 + h if j >= 2 else a0
            sb[top] = b0 + h if j % 2 else b0
            ss[top] = h
            top += 1
    return True
