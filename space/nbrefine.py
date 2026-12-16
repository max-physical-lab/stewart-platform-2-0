"""The heat field's facets (space/heat.py), in one kernel: every facet of the
parts (jobs) cut until no edge is longer than res, the largest piece of all
first, so when the budget runs out every part is left at the same
resolution; a piece is dropped as soon as no point of it can come within
fade of a partner (keep). Then the signed distance at each vertex (signed).

Slivers (CAD strips run 0.5 × 99 mm) are cut across their length only. A
flat cap (one long edge, the apex just off its middle) is bisected there into
two tapering slivers; cutting it into four would keep it a cap, 4^k pieces.
A tapering sliver (two long edges, one short) is the hard one with triangles
alone: halving it leaves a half-size sliver and a trapezoid, whose two
triangles taper again, 3^k pieces. Here the trapezoid stays one piece, a
band (u0 v0 v1 u1: ends u0u1 and v0v1, long sides u0v0 and u1v1), halved
along its length (2^k) until it is no longer than it is wide. Compact facets
are cut into four.

Geometry G (heat.py geometry), a tuple: 0–8 the partners' surfaces packed
(space/nbnear.py pack: P lo hi left right c r roots NT); then per partner q
of a job: 9 its surface, 10 11 the job's frame -> its frame (R, t), 12 a
bearing zone holds contact by design, 13 14 its world center and axis, 15 16
its radial and axial reach; 17 job j's partners are rows G[17][j]..G[17][j+1];
18 19 the jobs' frames -> world (R, t). A point in a partner's zone has no
distance to it.
"""

from __future__ import annotations

import heapq
import math

import numpy as np

from source.jitcache import fresh

from .ik import njit
from .nbnear import nearest, within

fresh(__file__)  # cached kernels keyed to every source they inline (source/jitcache.py)

FLAT = 0.25  # height / longest edge below which a facet is a sliver, not compact
FAR = 1e9  # mm: no partner within reach (JSON has no infinity)
_S3 = np.array([[0, 1, 2], [0, 2, 3]])  # a piece's triangles: rows of a band (or the first alone)


@njit(inline="always")
def _d(A, i, B, k):
    return math.sqrt((A[i, 0] - B[k, 0]) ** 2 + (A[i, 1] - B[k, 1]) ** 2 + (A[i, 2] - B[k, 2]) ** 2)


@njit(inline="always")
def _to(R, t, p, out):
    """out = R p + t."""
    for a in range(3):
        out[a] = R[a, 0] * p[0] + R[a, 1] * p[1] + R[a, 2] * p[2] + t[a]


@njit()
def _zoned(G, j, q, p, w):
    """Point p (job j's frame) in partner q's bearing zone?"""
    if not G[12][q]:
        return False
    _to(G[18][j], G[19][j], p, w)
    ZC, ZD = G[13][q], G[14][q]
    v0, v1, v2 = w[0] - ZC[0], w[1] - ZC[1], w[2] - ZC[2]
    a = v0 * ZD[0] + v1 * ZD[1] + v2 * ZD[2]
    rr = (v0 - a * ZD[0]) ** 2 + (v1 - a * ZD[1]) ** 2 + (v2 - a * ZD[2]) ** 2
    return abs(a) <= G[16][q] and rr <= G[15][q] ** 2


@njit()
def _near(G, q, p, lim, w, stack, out):
    """Does partner q come within lim of p (its job's frame)?"""
    _to(G[10][q], G[11][q], p, w)
    return within(G[0], G[1], G[3], G[4], G[5], G[6], G[7][G[9][q]], w[0], w[1], w[2], lim, stack, out)


@njit()
def keep(G, j, T, edge, fade, coarse, m, w, stack, out):
    """Can a point of triangle T (3×3, job j's frame) come within fade of a
    partner outside its zone? A facet's distance changes by at most its
    longest edge across it, so its corners bound it; one longer than coarse
    is bounded from its centroid m instead."""
    for a in range(3):
        m[a] = (T[0, a] + T[1, a] + T[2, a]) / 3
    rad = 0.0
    for r in range(3):
        rad = max(rad, math.sqrt((T[r, 0] - m[0]) ** 2 + (T[r, 1] - m[1]) ** 2 + (T[r, 2] - m[2]) ** 2))
    for q in range(G[17][j], G[17][j + 1]):
        if _zoned(G, j, q, T[0], w) and _zoned(G, j, q, T[1], w) and _zoned(G, j, q, T[2], w):
            continue
        if edge > coarse:
            if _near(G, q, m, fade + rad, w, stack, out):
                return True
        elif (
            _near(G, q, T[0], fade + edge, w, stack, out)
            and _near(G, q, T[1], fade + edge, w, stack, out)
            and _near(G, q, T[2], fade + edge, w, stack, out)
        ):
            return True
    return False


@njit()
def _look(G, PC, NV, idx, j, T, fade, coarse, m, w, stack, out):
    """Piece idx -> (kept, its longest edge)."""
    kept, top = False, 0.0
    for s in range(1 if NV[idx] == 3 else 2):
        for r in range(3):
            T[r] = PC[idx, _S3[s][r]]
        e = max(_d(T, 0, T, 1), _d(T, 1, T, 2), _d(T, 2, T, 0))
        top = max(top, e)
        kept = kept or keep(G, j, T, e, fade, coarse, m, w, stack, out)
    return kept, top


@njit(inline="always")
def _mid(S, i, k, o):
    for a in range(3):
        S[o, a] = (S[i, a] + S[k, a]) / 2


@njit(inline="always")
def _put(PC, NV, at, S, a, b, c, d=-1):
    """Piece at: rows a b c (d: a band's fourth) of S."""
    PC[at, 0], PC[at, 1], PC[at, 2] = S[a], S[b], S[c]
    if d >= 0:
        PC[at, 3] = S[d]
    NV[at] = 3 if d < 0 else 4


@njit()
def _split(S, nv, edge, PC, NV, at):
    """Piece S (rows 0..nv-1; rows 4.. scratch midpoints) cut into PC[at..] -> pieces."""
    if nv == 4:
        if max(_d(S, 0, S, 1), _d(S, 3, S, 2)) <= max(_d(S, 0, S, 3), _d(S, 1, S, 2)):  # as short as wide
            _put(PC, NV, at, S, 0, 1, 2)
            _put(PC, NV, at + 1, S, 0, 2, 3)
        else:
            _mid(S, 0, 1, 4)
            _mid(S, 3, 2, 5)
            _put(PC, NV, at, S, 0, 4, 5, 3)
            _put(PC, NV, at + 1, S, 4, 1, 2, 5)
        return 2
    e0, e1, e2 = _d(S, 0, S, 1), _d(S, 1, S, 2), _d(S, 2, S, 0)
    n = int(e0 > edge / 2) + int(e1 > edge / 2) + int(e2 > edge / 2)
    if n == 2:  # tapering (two long edges, apex x): a half-size copy at the apex and a band
        x = ((0 if e0 <= edge / 2 else 1 if e1 <= edge / 2 else 2) + 2) % 3
        y, z = (x + 1) % 3, (x + 2) % 3
        _mid(S, x, y, 4)
        _mid(S, z, x, 5)
        _put(PC, NV, at, S, x, 4, 5)
        _put(PC, NV, at + 1, S, 4, y, z, 5)
        return 2
    ux, uy, uz = S[1, 0] - S[0, 0], S[1, 1] - S[0, 1], S[1, 2] - S[0, 2]
    vx, vy, vz = S[2, 0] - S[0, 0], S[2, 1] - S[0, 1], S[2, 2] - S[0, 2]
    height = math.sqrt((uy * vz - uz * vy) ** 2 + (uz * vx - ux * vz) ** 2 + (ux * vy - uy * vx) ** 2) / edge
    if n == 3 and height > FLAT * edge:  # compact: into four
        _mid(S, 0, 1, 4)
        _mid(S, 1, 2, 5)
        _mid(S, 2, 0, 6)
        _put(PC, NV, at, S, 0, 4, 6)
        _put(PC, NV, at + 1, S, 4, 1, 5)
        _put(PC, NV, at + 2, S, 6, 5, 2)
        _put(PC, NV, at + 3, S, 4, 5, 6)
        return 4
    x = 0 if e0 >= e1 and e0 >= e2 else 1 if e1 >= e2 else 2  # a flat cap: bisect the longest edge
    y, z = (x + 1) % 3, (x + 2) % 3
    _mid(S, x, y, 4)
    _put(PC, NV, at, S, x, 4, z)
    _put(PC, NV, at + 1, S, 4, y, z)
    return 2


@njit()
def _grow3(A, n):
    B = np.empty((max(2 * len(A), n), A.shape[1], A.shape[2]))
    B[: len(A)] = A
    return B


@njit()
def _grow1(A, n):
    B = np.empty(max(2 * len(A), n), np.int64)
    B[: len(A)] = A
    return B


@njit()
def _slot(PC, NV, PJ, FREE, nfree, top):
    """A piece's slot: the most recently freed one, else a new one (PC and its columns double when every slot is in use). Returns the slot and
    the arrays, the free count and the number of slots ever used."""
    if nfree > 0:
        return FREE[nfree - 1], PC, NV, PJ, FREE, nfree - 1, top
    if top == len(PC):
        PC, NV, PJ, FREE = _grow3(PC, top + 1), _grow1(NV, top + 1), _grow1(PJ, top + 1), _grow1(FREE, top + 1)
    return top, PC, NV, PJ, FREE, nfree, top + 1


@njit()
def refine(F0, FJ, G, res, budget, fade, coarse):
    """Facets F0 (n×3×3) of jobs FJ -> (facets m×3×3, their jobs): at most
    budget in all, unless the parts' own kept facets are more. A piece's slot is
    freed when it is split, output or dropped, and the next piece takes it: PC
    holds the live pieces, not every piece made (the order of work is unchanged)."""
    n = len(F0) + 64
    PC, NV, PJ, FREE = np.empty((n, 4, 3)), np.empty(n, np.int64), np.empty(n, np.int64), np.empty(n, np.int64)
    OUT, OJ = np.empty((1024, 3, 3)), np.empty(1024, np.int64)
    T, S, m, w, out = np.empty((3, 3)), np.empty((8, 3)), np.empty(3), np.empty(3), np.empty((2, 3))
    CH, CNV = np.empty((4, 4, 3)), np.empty(4, np.int64)  # a split's pieces, before they take slots
    stack = np.empty(256, np.int64)
    heap = [(0.0, 0, 0)]
    heap.pop()
    final, pending, tie, nout, top, nfree = 0, 0, 0, 0, 0, 0
    for i in range(len(F0)):
        s, PC, NV, PJ, FREE, nfree, top = _slot(PC, NV, PJ, FREE, nfree, top)
        PC[s, :3], NV[s], PJ[s] = F0[i], 3, FJ[i]
        kept, e = _look(G, PC, NV, s, FJ[i], T, fade, coarse, m, w, stack, out)
        if kept:
            heapq.heappush(heap, (-e, tie, s))
            pending, tie = pending + 1, tie + 1
        else:
            FREE[nfree], nfree = s, nfree + 1
    while heap:
        neg, _, idx = heapq.heappop(heap)
        edge, nv, j = -neg, NV[idx], PJ[idx]
        pending -= nv - 2
        if edge <= res or final + pending + 4 > budget:  # past the budget: as it is
            if nout + 2 > len(OUT):
                OUT, OJ = _grow3(OUT, nout + 2), _grow1(OJ, nout + 2)
            for s in range(nv - 2):
                for r in range(3):
                    OUT[nout, r] = PC[idx, _S3[s][r]]
                OJ[nout], nout = j, nout + 1
            final += nv - 2
            FREE[nfree], nfree = idx, nfree + 1
            continue
        S[:4] = PC[idx]
        FREE[nfree], nfree = idx, nfree + 1  # its piece is in S now
        k = _split(S, nv, edge, CH, CNV, 0)
        for c in range(k):
            s, PC, NV, PJ, FREE, nfree, top = _slot(PC, NV, PJ, FREE, nfree, top)
            PC[s], NV[s], PJ[s] = CH[c], CNV[c], j
            kept, e = _look(G, PC, NV, s, j, T, fade, coarse, m, w, stack, out)
            if kept:
                heapq.heappush(heap, (-e, tie, s))
                pending, tie = pending + NV[s] - 2, tie + 1
            else:
                FREE[nfree], nfree = s, nfree + 1
    return OUT[:nout], OJ[:nout]


@njit()
def signed(X, j, G):
    """Signed distance at each point X (n×3, job j's frame) to the nearest
    partner whose zone does not hold it (< 0 inside it; FAR: none)."""
    d = np.full(len(X), FAR)
    w, out, stack = np.empty(3), np.empty((2, 3)), np.empty(256, np.int64)
    for i in range(len(X)):
        for q in range(G[17][j], G[17][j + 1]):
            if _zoned(G, j, q, X[i], w):
                continue
            _to(G[10][q], G[11][q], X[i], w)
            s = nearest(G[0], G[1], G[3], G[4], G[5], G[6], G[7][G[9][q]], G[8], w[0], w[1], w[2], stack, out)
            d[i] = min(d[i], s)
    return d
