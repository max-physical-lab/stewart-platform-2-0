"""Compiled kernels of the error-ball certificates (space/drift.py): per pair
they run in microseconds where numpy's per-call overhead costs ~100 µs.
Scalar arithmetic throughout (numba's `@` on 3-vectors calls BLAS and
allocates: ten times slower). States are 13 placements: the pose (index 0),
then its twelve extremes (+ then −). Hulls are flat (points N×3 with offsets
per part); pieces are padded (parts×pieces×3 centers, radii, counts).
"""

from __future__ import annotations

import math

import numpy as np

from .ik import njit


@njit()
def rot(w, q, R):
    x, y, z = w[0], w[1], w[2]
    c, s = math.cos(q), math.sin(q)
    v = 1 - c
    R[0, 0], R[0, 1], R[0, 2] = c + x * x * v, x * y * v - z * s, x * z * v + y * s
    R[1, 0], R[1, 1], R[1, 2] = y * x * v + z * s, c + y * y * v, y * z * v - x * s
    R[2, 0], R[2, 1], R[2, 2] = z * x * v - y * s, z * y * v + x * s, c + z * z * v


@njit()
def screws(P, W, q, R, t):
    """Rotations by q[n] about the lines through P[n] along W[n] -> R n×3×3, t n×3 (filled)."""
    for n in range(len(q)):
        rot(W[n], q[n], R[n])
        for a in range(3):
            t[n, a] = P[n, a] - (R[n, a, 0] * P[n, 0] + R[n, a, 1] * P[n, 1] + R[n, a, 2] * P[n, 2])


@njit(inline="always")
def _mv(R, v, out):
    for a in range(3):
        out[a] = R[a, 0] * v[0] + R[a, 1] * v[1] + R[a, 2] * v[2]


@njit(inline="always")
def _mtv(R, v, out):  # Rᵀ·v
    for a in range(3):
        out[a] = R[0, a] * v[0] + R[1, a] * v[1] + R[2, a] * v[2]


@njit(inline="always")
def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


@njit()
def sigma(g, lo):
    """Largest singular value of the 3×3 matrix with columns g[lo], g[lo+1],
    g[lo+2] (the largest eigenvalue of its Gram matrix, trigonometric cubic)."""
    c0, c1, c2 = g[lo], g[lo + 1], g[lo + 2]
    a, b, d = _dot(c0, c0), _dot(c1, c1), _dot(c2, c2)
    x, y, z = _dot(c0, c1), _dot(c1, c2), _dot(c0, c2)
    p1 = x * x + y * y + z * z
    if p1 < 1e-30:
        return math.sqrt(max(a, b, d))
    q = (a + b + d) / 3
    p = math.sqrt(((a - q) ** 2 + (b - q) ** 2 + (d - q) ** 2 + 2 * p1) / 6)
    B0, B1, B2, B4, B5, B8 = (a - q) / p, x / p, z / p, (b - q) / p, y / p, (d - q) / p
    det = B0 * (B4 * B8 - B5 * B5) - B1 * (B1 * B8 - B5 * B2) + B2 * (B1 * B5 - B4 * B2)
    phi = math.acos(max(-1.0, min(1.0, det / 2))) / 3
    return math.sqrt(max(0.0, q + 2 * p * math.cos(phi)))


@njit()
def halves(f, g):
    """Six per-axis vectors from twelve f (+ then −: the side of larger
    magnitude, as +, into g) -> σ of the translation half and the rotation half."""
    for k in range(6):
        if _dot(f[k], f[k]) >= _dot(f[k + 6], f[k + 6]):
            g[k, 0], g[k, 1], g[k, 2] = f[k, 0], f[k, 1], f[k, 2]
        else:
            g[k, 0], g[k, 1], g[k, 2] = -f[k + 6, 0], -f[k + 6, 1], -f[k + 6, 2]
    return sigma(g, 0), sigma(g, 3)


@njit()
def spin(R, f, g):
    """σ of the turns R[s]·R[0]ᵀ over the extremes (both halves); f, g scratch 12×3, 6×3."""
    for s in range(12):
        A, B = R[s + 1], R[0]
        m = np.empty((3, 3))
        for a in range(3):
            for b in range(3):
                m[a, b] = A[a, 0] * B[b, 0] + A[a, 1] * B[b, 1] + A[a, 2] * B[b, 2]
        v0, v1, v2 = m[2, 1] - m[1, 2], m[0, 2] - m[2, 0], m[1, 0] - m[0, 1]
        sn = math.sqrt(v0 * v0 + v1 * v1 + v2 * v2) / 2
        k = math.atan2(sn, (m[0, 0] + m[1, 1] + m[2, 2] - 1) / 2) / (2 * sn) if sn > 1e-12 else 0.5
        f[s, 0], f[s, 1], f[s, 2] = v0 * k, v1 * k, v2 * k
    return halves(f, g)


@njit()
def carry(R, t, c, r, sw0, sw1, f, g):
    """How far a sphere (c, r) moves over the ball, carried by placements (R, t) 13×."""
    c0, x = np.empty(3), np.empty(3)
    _mv(R[0], c, c0)
    for s in range(12):
        _mv(R[s + 1], c, x)
        for a in range(3):
            f[s, a] = x[a] + t[s + 1, a] - c0[a] - t[0, a]
    a, b = halves(f, g)
    return max(a + r * sw0, b + r * sw1)


@njit()
def rel(R, t, i, k):
    """k's placement in i's frame per state (R, t: states×parts×…)."""
    n = R.shape[0]
    Rr, tr = np.empty((n, 3, 3)), np.empty((n, 3))
    d = np.empty(3)
    for s in range(n):
        A, B = R[s, i], R[s, k]
        for a in range(3):
            for b in range(3):
                Rr[s, a, b] = A[0, a] * B[0, b] + A[1, a] * B[1, b] + A[2, a] * B[2, b]
            d[a] = t[s, k, a] - t[s, i, a]
        _mtv(A, d, tr[s])
    return Rr, tr


@njit()
def inverse(R, t):
    n = R.shape[0]
    Ri, ti = np.empty((n, 3, 3)), np.empty((n, 3))
    for s in range(n):
        for a in range(3):
            for b in range(3):
                Ri[s, a, b] = R[s, b, a]
        _mtv(R[s], t[s], ti[s])
        for a in range(3):
            ti[s, a] = -ti[s, a]
    return Ri, ti


@njit()
def within(pc, pr, pn, i, k, R, t, base):
    """k held in i's frame (R, t: k in i per state): the largest carry of a
    piece of k whose sphere comes within base + its carry of one of i's."""
    f, g, x = np.empty((12, 3)), np.empty((6, 3)), np.empty(3)
    sw0, sw1 = spin(R, f, g)
    most = 0.0
    for a in range(pn[k]):
        d = carry(R, t, pc[k, a], pr[k, a], sw0, sw1, f, g)
        if d <= most:
            continue
        _mv(R[0], pc[k, a], x)
        for b in range(pn[i]):
            e0, e1, e2 = x[0] + t[0, 0] - pc[i, b, 0], x[1] + t[0, 1] - pc[i, b, 1], x[2] + t[0, 2] - pc[i, b, 2]
            if math.sqrt(e0 * e0 + e1 * e1 + e2 * e2) - pr[i, b] - pr[k, a] < base + d:
                most = d
                break
    return most


@njit()
def support(H, lo, hi, n0, n1, n2):
    m = -math.inf
    for j in range(lo, hi):
        v = H[j, 0] * n0 + H[j, 1] * n1 + H[j, 2] * n2
        if v > m:
            m = v
    return m


@njit()
def lowest(V, lo, hi, axis, R, t):
    """Points V[lo:hi] (k's, in its frame) carried by k's placements in i's
    frame (R, t: the 13 states) -> (their least height along `axis` here,
    its first-order lower bound over the ball). Each point's height is
    linear in the pose error to first order, so it falls over the ball by at
    most the larger of its Euclidean sums over the translation and rotation
    axes (read at the extremes); the least of (height − that) over the
    points bounds the least height wherever the lowest point changes."""
    m, tau, g = np.empty((13, 3)), np.empty(13), np.empty(13)
    for s in range(13):
        _mtv(R[s], axis, m[s])
        tau[s] = _dot(axis, t[s])
    here, low = math.inf, math.inf
    for j in range(lo, hi):
        for s in range(13):
            g[s] = V[j, 0] * m[s, 0] + V[j, 1] * m[s, 1] + V[j, 2] * m[s, 2] + tau[s]
        a0, a1 = 0.0, 0.0
        for a in range(6):
            x = max(abs(g[a + 1] - g[0]), abs(g[a + 7] - g[0]))
            if a < 3:
                a0 += x * x
            else:
                a1 += x * x
        here = min(here, g[0])
        low = min(low, g[0] - max(math.sqrt(a0), math.sqrt(a1)))
    return here, low


@njit()
def slab(H, off, i, k, axis, R, t):
    """Gap of parts i and k along `axis` (fixed in i's frame; i's hull held,
    k's carried) -> (gap here, its first-order lower bound over the ball)."""
    hi = support(H, off[i], off[i + 1], axis[0], axis[1], axis[2])
    here, low = lowest(H, off[k], off[k + 1], axis, R, t)
    return here - hi, low - hi


@njit()
def _farthest(H, lo, hi, n0, n1, n2):
    m, at = -math.inf, lo
    for j in range(lo, hi):
        v = H[j, 0] * n0 + H[j, 1] * n1 + H[j, 2] * n2
        if v > m:
            m, at = v, j
    return at


@njit()
def separate(H, off, i, k, R, t, steps):
    """Direction from i's convex hull to k's at (R, t) (k in i's frame), by
    Gilbert's algorithm on support points -> (axis, found)."""
    v, w, b, m = np.empty(3), np.empty(3), np.empty(3), np.empty(3)
    _mv(R, H[off[k]], b)
    for a in range(3):
        v[a] = b[a] + t[a] - H[off[i], a]
    for _ in range(steps):
        _mtv(R, v, m)
        jb = _farthest(H, off[k], off[k + 1], -m[0], -m[1], -m[2])
        ja = _farthest(H, off[i], off[i + 1], v[0], v[1], v[2])
        _mv(R, H[jb], b)
        for a in range(3):
            w[a] = b[a] + t[a] - H[ja, a]
        vv = _dot(v, v)
        if vv - _dot(v, w) <= 1e-9 * vv:
            break
        d0, d1, d2 = w[0] - v[0], w[1] - v[1], w[2] - v[2]
        u = max(0.0, min(1.0, -(v[0] * d0 + v[1] * d1 + v[2] * d2) / (d0 * d0 + d1 * d1 + d2 * d2)))
        v[0], v[1], v[2] = v[0] + u * d0, v[1] + u * d1, v[2] + u * d2
        if _dot(v, v) < 1e-18:
            return v, False
    n = math.sqrt(_dot(v, v))
    if n < 1e-9:
        return v, False
    return v / n, True


@njit()
def pads(R, t, c, r):
    """Each part's whole sphere carried over the ball (R, t: states×parts×…)."""
    out = np.empty(len(r))
    f, g = np.empty((12, 3)), np.empty((6, 3))
    for p in range(len(r)):
        Rp, tp = np.ascontiguousarray(R[:, p]), np.ascontiguousarray(t[:, p])
        sw0, sw1 = spin(Rp, f, g)
        out[p] = carry(Rp, tp, c[p], r[p], sw0, sw1, f, g)
    return out


@njit()
def winding(p, V, F, out):
    """Winding numbers of points p (n×3) about the closed surface (V, F) -> out (n):
    1 inside, 0 outside (van Oosterom–Strackee solid angles)."""
    for n in range(p.shape[0]):
        w = 0.0
        for f in range(F.shape[0]):
            ax, ay, az = V[F[f, 0], 0] - p[n, 0], V[F[f, 0], 1] - p[n, 1], V[F[f, 0], 2] - p[n, 2]
            bx, by, bz = V[F[f, 1], 0] - p[n, 0], V[F[f, 1], 1] - p[n, 1], V[F[f, 1], 2] - p[n, 2]
            cx, cy, cz = V[F[f, 2], 0] - p[n, 0], V[F[f, 2], 1] - p[n, 1], V[F[f, 2], 2] - p[n, 2]
            la, lb, lc = math.sqrt(ax * ax + ay * ay + az * az), math.sqrt(bx * bx + by * by + bz * bz), \
                math.sqrt(cx * cx + cy * cy + cz * cz)
            num = ax * (by * cz - bz * cy) + ay * (bz * cx - bx * cz) + az * (bx * cy - by * cx)
            den = la * lb * lc + (ax * bx + ay * by + az * bz) * lc + (ax * cx + ay * cy + az * cz) * lb \
                + (bx * cx + by * cy + bz * cz) * la
            w += math.atan2(num, den)
        out[n] = w / (2 * math.pi)
