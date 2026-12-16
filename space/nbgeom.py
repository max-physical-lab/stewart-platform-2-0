"""Compiled kernels of the error-ball certificates (space/drift.py): per pair
they run in microseconds where numpy's per-call overhead costs ~100 µs. Scalar
arithmetic throughout (numba's `@` on 3-vectors calls BLAS and allocates: ten
times slower). States are the NS placements of space/nbfall.py. Hulls are flat
(points N×3 with offsets per part); pieces padded (parts×pieces×3 centers, radii,
counts)."""

from __future__ import annotations

import math

import numpy as np

from source.jitcache import fresh

from .ik import njit, rot_into
from .nbfall import FORM, NS, _dot, fall, fall3, fall_cap

fresh(__file__)  # cached kernels keyed to every source they inline (source/jitcache.py)
PRUNE = 24  # points: from this many, lowest() caps their fall first and skips the high ones


@njit()
def screws(P, W, q, R, t):
    """Rotations by q[n] about the lines through P[n] along W[n] -> R n×3×3, t n×3 (filled)."""
    for n in range(len(q)):
        rot_into(W[n], q[n], R[n])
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


@njit()
def spin(R, f, g, h, rr):
    """fall3 of the turns R[s]·R[0]ᵀ (rotation vectors) over the states, at
    ratio rr; f, g, h scratch NS×3, 6×3, 6×3."""
    for s in range(NS):
        A, B = R[s], R[0]

        def m(a, b):  # (A·Bᵀ)[a, b]; called in this iteration only (numba inlines it)
            return A[a, 0] * B[b, 0] + A[a, 1] * B[b, 1] + A[a, 2] * B[b, 2]  # noqa: B023 m is called only within this iteration of s (A, B rebind each pass; numba inlines it)

        v0, v1, v2 = m(2, 1) - m(1, 2), m(0, 2) - m(2, 0), m(1, 0) - m(0, 1)
        sn = math.sqrt(v0 * v0 + v1 * v1 + v2 * v2) / 2
        k = math.atan2(sn, (m(0, 0) + m(1, 1) + m(2, 2) - 1) / 2) / (2 * sn) if sn > 1e-12 else 0.5
        f[s, 0], f[s, 1], f[s, 2] = v0 * k, v1 * k, v2 * k
    return fall3(f, g, h, rr)


@njit()
def carry(R, t, c, r, sw, f, g, h, rr):
    """How far a sphere (c, r) moves over the ball, carried by placements (R,
    t) NS× (sw: spin's of R; rr their ratio): its center's travel and r
    times the turn, each half's slopes together, then both rests."""
    for s in range(NS):
        for a in range(3):
            f[s, a] = R[s, a, 0] * c[0] + R[s, a, 1] * c[1] + R[s, a, 2] * c[2] + t[s, a]
    a, b, q = fall3(f, g, h, rr)
    return max(a + r * sw[0], b + r * sw[1]) + q + r * sw[2]


@njit()
def rel_into(R, t, i, k, Rr, tr, d, lo, hi):
    """k's placement in i's frame at states lo..hi−1 into Rr, tr; d scratch 3.
    Allocation-free: the probe's hot path (rel is the allocating wrapper).
    Outputs must not alias the inputs: Rr/tr are written while R/t are still read, so in-place use is wrong.
    """
    for s in range(lo, hi):
        A, B = R[s, i], R[s, k]
        for a in range(3):
            for b in range(3):
                Rr[s, a, b] = A[0, a] * B[0, b] + A[1, a] * B[1, b] + A[2, a] * B[2, b]
            d[a] = t[s, k, a] - t[s, i, a]
        _mtv(A, d, tr[s])


@njit()
def rel(R, t, i, k):
    """k's placement in i's frame per state (R, t: states×parts×…)."""
    n = R.shape[0]
    Rr, tr = np.empty((n, 3, 3)), np.empty((n, 3))
    rel_into(R, t, i, k, Rr, tr, np.empty(3), 0, n)
    return Rr, tr


@njit()
def inverse_into(R, t, Ri, ti):
    """Each state's inverse placement (Rᵀ, −Rᵀ·t) into Ri, ti (inverse is the allocating wrapper).
    Outputs must not alias the inputs: each state writes Ri before reading R, so in-place use is wrong.
    """
    for s in range(R.shape[0]):
        for a in range(3):
            for b in range(3):
                Ri[s, a, b] = R[s, b, a]
        _mtv(R[s], t[s], ti[s])
        for a in range(3):
            ti[s, a] = -ti[s, a]


@njit()
def inverse(R, t):
    n = R.shape[0]
    Ri, ti = np.empty((n, 3, 3)), np.empty((n, 3))
    inverse_into(R, t, Ri, ti)
    return Ri, ti


@njit()
def within(pc, pr, pn, i, k, R, t, base, rr):
    """k held in i's frame (R, t: k in i per state): the largest carry of a
    piece of k whose sphere comes within base + its carry of one of i's."""
    return within_w(pc, pr, pn, i, k, R, t, base, rr, work())


@njit()
def within_w(pc, pr, pn, i, k, R, t, base, rr, w):
    f, g, h, x = w[11:]
    sw = spin(R, f, g, h, rr)
    most = 0.0
    for a in range(pn[k]):
        d = carry(R, t, pc[k, a], pr[k, a], sw, f, g, h, rr)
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
def work():
    """Scratch for lowest_w and within_w: allocating it per call costs ~50 ns an array."""
    return (
        np.empty((NS, 3)),
        np.empty(NS),
        np.empty(NS),
        np.empty(6),
        np.empty(6),
        np.empty((2, 3)),
        np.empty(3),
        np.empty(27),
        np.empty(27),
        np.empty(5),
        np.empty(5),
        np.empty((NS, 3)),
        np.empty((6, 3)),
        np.empty((6, 3)),
        np.empty(3),
    )


@njit()
def lowest(V, lo, hi, axis, R, t, rr):
    return lowest_w(V, lo, hi, axis, R, t, rr, work())


@njit()
def lowest_w(V, lo, hi, axis, R, t, rr, w):
    """Points V[lo:hi] (k's, in its frame) carried by k's placements in i's
    frame (R, t: the NS states; rr their ratio) -> (their least height along `axis` here,
    its lower bound over the ball to second order). Each point's height
    falls by at most its own fall; the least of (height − that) over the
    points bounds the least height wherever the lowest point changes.
    From PRUNE points on, a cap on every point's fall (nbfall.fall_cap over
    their box) skips the points whose height less the cap cannot lower that
    least, the lowest point taken first: the same two values, a 28-state
    fall for a few points instead of all (a hull's are spread over tens of
    mm along the axis; the falls are a few)."""
    m, tau, x, g, h, b0, b1, v0, v1, n0, n1 = w[:11]
    for s in range(NS):
        _mtv(R[s], axis, m[s])
        tau[s] = _dot(axis, t[s])
    here, low = math.inf, math.inf
    if hi <= lo:
        return here, low
    cap, first = math.inf, lo  # no point skipped
    if hi - lo >= PRUNE:  # a cap on every point's fall: a point whose height less it cannot lower `low` is skipped
        for q in range(3):
            b0[0, q], b0[1, q] = math.inf, -math.inf
        for j in range(lo, hi):
            x0 = V[j, 0] * m[0, 0] + V[j, 1] * m[0, 1] + V[j, 2] * m[0, 2] + tau[0]
            if x0 < here:
                here, first = x0, j
            for q in range(3):
                b0[0, q], b0[1, q] = min(b0[0, q], V[j, q]), max(b0[1, q], V[j, q])
        for q in range(3):
            b1[q] = (b0[0, q] + b0[1, q]) / 2
        rad = math.sqrt((b0[1, 0] - b0[0, 0]) ** 2 + (b0[1, 1] - b0[0, 1]) ** 2 + (b0[1, 2] - b0[0, 2]) ** 2) / 2
        cap = fall_cap(m, tau, b1, rad * (1 + 1e-9), rr, x, v0, v1, n0, n1)
    for k in range(lo - 1 if cap < math.inf else lo, hi):  # the lowest point first: its bound sets `low`
        j = first if k < lo else k
        x0 = V[j, 0] * m[0, 0] + V[j, 1] * m[0, 1] + V[j, 2] * m[0, 2] + tau[0]
        here = min(here, x0)
        if x0 - cap >= low:
            continue
        for s in range(NS):
            x[s] = V[j, 0] * m[s, 0] + V[j, 1] * m[s, 1] + V[j, 2] * m[s, 2] + tau[s]
        a, b = fall(x, g, h, rr, FORM)
        low = min(low, x[0] - a - b)
    return here, low


@njit()
def slab(H, off, i, k, axis, R, t, rr):
    """Gap of parts i and k along `axis` (fixed in i's frame; i's hull held,
    k's carried) -> (gap here, its lower bound over the ball)."""
    return slab_w(H, off, i, k, axis, R, t, rr, work())


@njit()
def slab_w(H, off, i, k, axis, R, t, rr, w):
    hi = support(H, off[i], off[i + 1], axis[0], axis[1], axis[2])
    here, low = lowest_w(H, off[k], off[k + 1], axis, R, t, rr, w)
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
def pads(R, t, c, r, rr, grp):
    """Each part's whole sphere carried over the ball (R, t: states×parts×…; rr each one's ratio;
    grp: parts of one body and ratio share a group, so their turns' fall (spin) is computed once).
    A body the same at every state (the frame) carries its parts by exactly 0 below ratio 1: every
    difference in fall3 is then 0, and so are rest(0, 0, r) and the spin (R·Rᵀ's antisymmetric part
    sums the same products in the same order)."""
    out = np.empty(len(r))
    f, g, h, Rp, tp = np.empty((NS, 3)), np.empty((6, 3)), np.empty((6, 3)), np.empty((NS, 3, 3)), np.empty((NS, 3))
    G = grp.max() + 1
    sw, done, still = np.empty((G, 3)), np.zeros(G, np.bool_), np.zeros(G, np.bool_)
    for p in range(len(r)):
        q = grp[p]
        if done[q] and still[q] and rr[p] < 1:  # carried nowhere (the frame): its carry is exactly 0
            out[p] = 0.0
            continue
        Rp[:], tp[:] = R[:, p], t[:, p]
        if not done[q]:
            sw[q, 0], sw[q, 1], sw[q, 2] = spin(Rp, f, g, h, rr[p])
            still[q] = (Rp == Rp[0]).all() and (tp == tp[0]).all()
            done[q] = True
        out[p] = carry(Rp, tp, c[p], r[p], sw[q], f, g, h, rr[p])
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
            la, lb, lc = (
                math.sqrt(ax * ax + ay * ay + az * az),
                math.sqrt(bx * bx + by * by + bz * bz),
                math.sqrt(cx * cx + cy * cy + cz * cz),
            )
            num = ax * (by * cz - bz * cy) + ay * (bz * cx - bx * cz) + az * (bx * cy - by * cx)
            den = (
                la * lb * lc
                + (ax * bx + ay * by + az * bz) * lc
                + (ax * cx + ay * cy + az * cz) * lb
                + (bx * cx + by * cy + bz * cz) * la
            )
            w += math.atan2(num, den)
        out[n] = w / (2 * math.pi)
