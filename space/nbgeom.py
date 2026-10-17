"""Compiled kernels of the error-ball certificates (space/drift.py): per pair
they run in microseconds where numpy's per-call overhead costs ~100 µs.
States are 13 placements: the pose (index 0), then its twelve extremes
(+ then −). Hulls are flat (points N×3 with offsets per part); pieces are
padded (parts×DEPTH²×3 centers, radii, counts).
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
        t[n] = P[n] - R[n] @ P[n]


@njit()
def sigma(c0, c1, c2):
    """Largest singular value of the 3×3 matrix with columns c0, c1, c2 (the
    largest eigenvalue of its Gram matrix, by the trigonometric cubic)."""
    a, b, d = c0 @ c0, c1 @ c1, c2 @ c2
    x, y, z = c0 @ c1, c1 @ c2, c0 @ c2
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
def turn(R):
    """Rotation vector (axis × angle) of R."""
    v = np.array([R[2, 1] - R[1, 2], R[0, 2] - R[2, 0], R[1, 0] - R[0, 1]])
    s = math.sqrt(v @ v) / 2
    a = math.atan2(s, (R[0, 0] + R[1, 1] + R[2, 2] - 1) / 2)
    return v * (a / (2 * s)) if s > 1e-12 else v / 2


@njit()
def halves(f):
    """Six per-axis vectors from twelve (+ then −: the side of larger
    magnitude, as +) -> σ of the translation half and of the rotation half."""
    g = np.empty((6, 3))
    for k in range(6):
        g[k] = f[k] if math.sqrt(f[k] @ f[k]) >= math.sqrt(f[k + 6] @ f[k + 6]) else -f[k + 6]
    return sigma(g[0], g[1], g[2]), sigma(g[3], g[4], g[5])


@njit()
def spin(R):
    """σ of the turns R[s]·R[0]ᵀ over the extremes (both halves)."""
    w = np.empty((12, 3))
    for s in range(12):
        w[s] = turn(R[s + 1] @ R[0].T)
    return halves(w)


@njit()
def carry(R, t, c, r, sw0, sw1):
    """How far a sphere (c, r) moves over the ball, carried by placements (R, t) 13×."""
    c0 = R[0] @ c + t[0]
    v = np.empty((12, 3))
    for s in range(12):
        v[s] = R[s + 1] @ c + t[s + 1] - c0
    a, b = halves(v)
    return max(a + r * sw0, b + r * sw1)


@njit()
def rel(R, t, i, k):
    """k's placement in i's frame per state (R, t: states×parts×…)."""
    n = R.shape[0]
    Rr, tr = np.empty((n, 3, 3)), np.empty((n, 3))
    for s in range(n):
        Rr[s] = R[s, i].T @ R[s, k]
        tr[s] = R[s, i].T @ (t[s, k] - t[s, i])
    return Rr, tr


@njit()
def inverse(R, t):
    n = R.shape[0]
    Ri, ti = np.empty((n, 3, 3)), np.empty((n, 3))
    for s in range(n):
        Ri[s] = R[s].T
        ti[s] = -(R[s].T @ t[s])
    return Ri, ti


@njit()
def within(pc, pr, pn, i, k, R, t, base):
    """k held in i's frame (R, t: k in i per state): the largest carry of a
    piece of k whose sphere comes within base + its carry of one of i's."""
    sw0, sw1 = spin(R)
    most = 0.0
    for a in range(pn[k]):
        d = carry(R, t, pc[k, a], pr[k, a], sw0, sw1)
        if d <= most:
            continue
        x = R[0] @ pc[k, a] + t[0]
        for b in range(pn[i]):
            g = x - pc[i, b]
            if math.sqrt(g @ g) - pr[i, b] - pr[k, a] < base + d:
                most = d
                break
    return most


@njit()
def support(H, lo, hi, n):
    m = -math.inf
    for j in range(lo, hi):
        v = H[j] @ n
        if v > m:
            m = v
    return m


@njit()
def slab(H, off, i, k, axis, R, t):
    """Gap of parts i and k along `axis` (fixed in i's frame) per state ->
    (gap here, its first-order closure over the ball)."""
    hi = support(H, off[i], off[i + 1], axis)
    g = np.empty(R.shape[0])
    for s in range(R.shape[0]):
        m = R[s].T @ axis
        g[s] = axis @ t[s] - support(H, off[k], off[k + 1], -m) - hi
    best0, best1 = 0.0, 0.0
    for a in range(6):
        u, v = max(0.0, g[0] - g[a + 1]), max(0.0, g[0] - g[a + 7])
        x = max(u, v)
        if a < 3:
            best0 += x * x
        else:
            best1 += x * x
    return g[0], max(math.sqrt(best0), math.sqrt(best1))


@njit()
def _farthest(H, lo, hi, n):
    m, at = -math.inf, lo
    for j in range(lo, hi):
        v = H[j] @ n
        if v > m:
            m, at = v, j
    return H[at]


@njit()
def separate(H, off, i, k, R, t, steps):
    """Direction from i's convex hull to k's at (R, t) (k in i's frame), by
    Gilbert's algorithm on support points -> (axis, found)."""
    v = R @ H[off[k]] + t - H[off[i]]
    for _ in range(steps):
        b = _farthest(H, off[k], off[k + 1], -(R.T @ v))
        w = R @ b + t - _farthest(H, off[i], off[i + 1], v)
        vv = v @ v
        if vv - v @ w <= 1e-9 * vv:
            break
        d = w - v
        v = v + d * max(0.0, min(1.0, -(v @ d) / (d @ d)))
        if v @ v < 1e-18:
            return v, False
    n = math.sqrt(v @ v)
    return (v / n, True) if n >= 1e-9 else (v, False)


@njit()
def pads(R, t, c, r):
    """Each part's whole sphere carried over the ball (R, t: states×parts×…)."""
    out = np.empty(len(r))
    for p in range(len(r)):
        sw0, sw1 = spin(R[:, p])
        out[p] = carry(R[:, p], t[:, p], c[p], r[p], sw0, sw1)
    return out
