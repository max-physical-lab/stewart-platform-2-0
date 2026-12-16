"""A bound to second order on how close two meshes come over the error
ball (space/drift.py tree): each part's triangles in a binary tree of
spheres (split at the median of their centroids), the two trees walked
together with k carried in i's frame (the NS states of space/nbfall.py). A pair of nodes is
clear when their spheres stay base apart however far k's sphere is carried
(nbgeom carry), when the hulls' gap along a step of Gilbert's search (here)
less that carry does, or when a slab along the axis it ends at does, vertex
by vertex (nbgeom lowest); otherwise the larger node splits.
Two leaves (one triangle each) that neither clears give their bound: the
least such bound is the pair's, a lower bound on its distance anywhere in
the ball to second order (each point's own motion bounded: space/nbfall.py
fall), so unlike a distance's own closure read at the states it holds
where the nearest features change.
"""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import NDArray

from source.jitcache import fresh

from .ik import njit
from .nbfall import NS, _dot
from .nbgeom import _mtv, _mv, carry, lowest_w, spin, work
from .nbtri import tri_tri

fresh(__file__)  # cached kernels keyed to every source they inline (source/jitcache.py)

LEAF = 1  # triangles per leaf
SLAB = 256  # points per node at most for the hulls' tests (larger: spheres only); 64: passes 25 % slower, 1024: 30 %
STEPS = 40  # Gilbert steps


@njit()
def _build(tri, cent, order, lo, hi, left, right, c, r):
    """Median splits down to LEAF triangles, depth first (node n's triangles
    are order[lo[n]/3 : hi[n]/3]; its children follow it) -> node count."""
    m = len(cent)
    idx = np.arange(m)
    stack = np.empty((64, 3), np.int64)  # (first, count, parent·2 + side)
    stack[0, 0], stack[0, 1], stack[0, 2], top, n = 0, m, -1, 1, 0
    while top:
        top -= 1
        s0, cnt, up = stack[top, 0], stack[top, 1], stack[top, 2]
        if up >= 0:
            if up % 2 == 0:
                left[up // 2] = n
            else:
                right[up // 2] = n
        seg = idx[s0 : s0 + cnt]
        lo[n], hi[n], left[n], right[n] = 3 * s0, 3 * (s0 + cnt), -1, -1
        mn, mx = np.full(3, math.inf), np.full(3, -math.inf)
        for j in range(cnt):
            for v in range(3):
                for a in range(3):
                    mn[a], mx[a] = min(mn[a], tri[seg[j], v, a]), max(mx[a], tri[seg[j], v, a])
        for a in range(3):
            c[n, a] = (mn[a] + mx[a]) / 2
        rr = 0.0
        for j in range(cnt):
            for v in range(3):
                e0, e1, e2 = tri[seg[j], v, 0] - c[n, 0], tri[seg[j], v, 1] - c[n, 1], tri[seg[j], v, 2] - c[n, 2]
                rr = max(rr, e0 * e0 + e1 * e1 + e2 * e2)
        r[n] = math.sqrt(rr)
        if cnt > LEAF:
            cmn, cmx = np.full(3, math.inf), np.full(3, -math.inf)
            for j in range(cnt):
                for a in range(3):
                    cmn[a], cmx[a] = min(cmn[a], cent[seg[j], a]), max(cmx[a], cent[seg[j], a])
            ax = np.argmax(cmx - cmn)
            seg[:] = seg[np.argsort(cent[seg, ax], kind="mergesort")]
            h = cnt // 2
            stack[top, 0], stack[top, 1], stack[top, 2] = s0 + h, cnt - h, 2 * n + 1  # right, popped second
            stack[top + 1, 0], stack[top + 1, 1], stack[top + 1, 2] = s0, h, 2 * n
            top += 2
        n += 1
    order[:] = idx
    return n


def build(V, F) -> dict:
    """A part's tree: its triangles' corners in tree order (pts 3m×3; order:
    each one's face) and the nodes (lo, hi: corner range; left, right: −1 at
    a leaf; sphere c, r)."""
    tri = np.ascontiguousarray(np.asarray(V, float)[np.asarray(F)])
    m = len(tri)
    order, lo, hi, left, right = (np.empty(m, np.int64), *(np.empty(2 * m, np.int64) for _ in range(4)))
    c, r = np.empty((2 * m, 3)), np.empty(2 * m)
    n = _build(tri, np.ascontiguousarray(tri.mean(1)), order, lo, hi, left, right, c, r)
    return {
        "pts": tri[order].reshape(-1, 3),
        "order": order,
        "lo": lo[:n],
        "hi": hi[:n],
        "left": left[:n],
        "right": right[:n],
        "c": c[:n],
        "r": r[:n],
    }


Packed = tuple[
    NDArray[np.float64],
    NDArray[np.int64],
    NDArray[np.int64],
    NDArray[np.int64],
    NDArray[np.int64],
    NDArray[np.float64],
    NDArray[np.float64],
    NDArray[np.int64],
]  # pack's eight arrays


def pack(trees: list) -> Packed:
    """Trees of every part, flat: (pts, lo, hi, left, right, c, r, root per part)."""
    po = np.cumsum([0] + [len(t["pts"]) for t in trees])
    no = np.cumsum([0] + [len(t["lo"]) for t in trees])
    cat = lambda k, add: np.concatenate([t[k] + a for t, a in zip(trees, add[:-1], strict=True)])
    child = lambda k: np.concatenate([np.where(t[k] < 0, -1, t[k] + a) for t, a in zip(trees, no[:-1], strict=True)])
    return (
        np.ascontiguousarray(np.concatenate([t["pts"] for t in trees])),
        cat("lo", po),
        cat("hi", po),
        child("left"),
        child("right"),
        np.ascontiguousarray(np.concatenate([t["c"] for t in trees])),
        np.concatenate([t["r"] for t in trees]),
        no[:-1].astype(np.int64),
    )


@njit()
def _far(P, lo, hi, n0, n1, n2):
    m, at = -math.inf, lo
    for j in range(lo, hi):
        v = P[j, 0] * n0 + P[j, 1] * n1 + P[j, 2] * n2
        if v > m:
            m, at = v, j
    return at, m


@njit()
def axis(P, alo, ahi, blo, bhi, R, t, base, ca):
    """Direction from points b's hull (i's, held) to points a's (k's, at R, t)
    by Gilbert's algorithm -> (unit axis in i's frame, found, low): the first
    step whose gap along its direction (v·w/|v|, from the support points it
    takes anyway) less ca reaches base stops there, low that (else −inf)."""
    v, w, x, m = np.empty(3), np.empty(3), np.empty(3), np.empty(3)
    _mv(R, P[alo], x)
    for c in range(3):
        v[c] = x[c] + t[c] - P[blo, c]
    for _ in range(STEPS):
        _mtv(R, v, m)
        ja, _ = _far(P, alo, ahi, -m[0], -m[1], -m[2])
        jb, _ = _far(P, blo, bhi, v[0], v[1], v[2])
        _mv(R, P[ja], x)
        for c in range(3):
            w[c] = x[c] + t[c] - P[jb, c]
        vv = _dot(v, v)
        low = _dot(v, w) / math.sqrt(vv) - ca
        if low >= base:
            return v, False, low
        if vv - _dot(v, w) <= 1e-9 * vv:
            break
        d0, d1, d2 = w[0] - v[0], w[1] - v[1], w[2] - v[2]
        u = max(0.0, min(1.0, -(v[0] * d0 + v[1] * d1 + v[2] * d2) / (d0 * d0 + d1 * d1 + d2 * d2)))
        v[0], v[1], v[2] = v[0] + u * d0, v[1] + u * d1, v[2] + u * d2
        if _dot(v, v) < 1e-18:
            return v, False, -math.inf
    n = math.sqrt(_dot(v, v))
    if n < 1e-9:
        return v, False, -math.inf
    return v / n, True, -math.inf


@njit()
def _judge(P, lo, hi, left, c, r, a, b, R, t, base, rr, ca, x, A, nn, w):
    """Node pair (a of k, b of i)'s bound over the ball (ca: a's carry) ->
    low; low ≥ base clears it. Spheres first, then a slab along the two
    triangles' closest points (leaves) or the nodes' hulls' axis (Gilbert):
    while Gilbert's search goes, the gap here along its direction less a's
    carry (how far any point of a's sphere moves over the ball, as the
    spheres' bound reads it) is a bound on the pair's distance over the
    ball, and clears it once ≥ base; else, at the search's end, the slab
    along its axis, vertex by vertex (nbgeom lowest: tighter, ~1 µs)."""
    _mv(R[0], c[a], x)
    e0, e1, e2 = x[0] + t[0, 0] - c[b, 0], x[1] + t[0, 1] - c[b, 1], x[2] + t[0, 2] - c[b, 2]
    low = math.sqrt(e0 * e0 + e1 * e1 + e2 * e2) - r[a] - r[b] - ca
    if low >= base:
        return low
    if left[a] < 0 and left[b] < 0 and hi[a] - lo[a] == 3 and hi[b] - lo[b] == 3:  # two triangles
        for j in range(3):
            _mv(R[0], P[lo[a] + j], x)
            for q in range(3):
                A[j, q] = x[q] + t[0, q]
        n, ok = nn, tri_tri(A, P[lo[b] : hi[b]], nn)
    elif hi[a] - lo[a] <= SLAB and hi[b] - lo[b] <= SLAB:  # a gap that clears a's carry is a bound already
        n, ok, quick = axis(P, lo[a], hi[a], lo[b], hi[b], R[0], t[0], base, ca)
        if quick >= base:
            return max(low, quick)
    else:
        n, ok = nn, False
    if ok:
        _, top_b = _far(P, lo[b], hi[b], n[0], n[1], n[2])
        low = max(low, lowest_w(P, lo[a], hi[a], n, R, t, rr, w)[1] - top_b)
    return low


@njit(inline="always")
def _splits_a(left, r, a, b):
    """Which node of a pair least splits: a (True) or b."""
    return left[b] < 0 or (left[a] >= 0 and r[a] >= r[b])


@njit()
def least(P, lo, hi, left, right, c, r, ka, ib, R, t, base, early, rr, nk, leaf):
    """_least from no bound yet (see there)."""
    return _least(P, lo, hi, left, right, c, r, ka, ib, R, t, base, early, rr, nk, leaf, math.inf)


@njit()
def need(P, lo, hi, left, right, c, r, ka, ib, R, t, base, rr, nk):
    """least(early=False) with its branch and bound started from the first
    short leaf's own bound (the early walk's; a probe's need: space/probe.py
    Later). It prunes other pairs than least(early=False) does, so either may
    come out lower; both are lower bounds, short of base iff early is."""
    leaf = np.empty(2, np.int64)
    first = _least(P, lo, hi, left, right, c, r, ka, ib, R, t, base, True, rr, nk, leaf, math.inf)
    return _least(P, lo, hi, left, right, c, r, ka, ib, R, t, base, False, rr, nk, leaf, first)


@njit()
def _least(P, lo, hi, left, right, c, r, ka, ib, R, t, base, early, rr, nk, leaf, best):
    """Trees ka (k's root, carried by R, t: k in i's frame, NS states; nk its
    node count) and ib (i's root, held) -> a lower bound on their distance
    over the ball, inf where every node pair clears base (early: the first
    leaf pair short of base returns its bound, and leaf its two nodes; rr:
    the states' ratio, space/nbfall.py). A node of k's carry is the same for
    every node of i it meets: computed once. Past the first short leaf, a
    node pair is cleared at the least so far (branch and bound): its bound
    holds for every triangle under it, so what it holds is no less than that
    least, and the least found stays a lower bound on the distance (no less
    than the least over every leaf pair's own bound). best: the least so far
    to start from, inf or a leaf pair's own bound under base (need)."""
    f, g, h, x = np.empty((NS, 3)), np.empty((6, 3)), np.empty((6, 3)), np.empty(3)
    A, nn, w, memo = np.empty((3, 3)), np.empty(3), work(), np.full(nk, math.nan)
    sw = spin(R, f, g, h, rr)
    stack = np.empty((256, 2), np.int64)
    stack[0, 0], stack[0, 1], top = ka, ib, 1
    while top:
        top -= 1
        a, b = stack[top, 0], stack[top, 1]
        ca = memo[a - ka]
        if math.isnan(ca):
            ca = memo[a - ka] = carry(R, t, c[a], r[a], sw, f, g, h, rr)
        lim = min(base, best)  # a node pair whose bound reaches the least so far holds nothing under it
        low = _judge(P, lo, hi, left, c, r, a, b, R, t, lim, rr, ca, x, A, nn, w)
        if math.isnan(low):  # unreachable below ratio 1 (carry finite); never a clearance, never the least
            low = -math.inf
        if low >= lim:
            continue
        if left[a] < 0 and left[b] < 0:
            best = low
            if early:
                leaf[0], leaf[1] = a, b
                return best
            continue
        if top + 2 > len(stack):
            grown = np.empty((2 * len(stack), 2), np.int64)
            grown[:top] = stack[:top]
            stack = grown
        if _splits_a(left, r, a, b):
            stack[top, 0], stack[top, 1], stack[top + 1, 0], stack[top + 1, 1] = left[a], b, right[a], b
        else:
            stack[top, 0], stack[top, 1], stack[top + 1, 0], stack[top + 1, 1] = a, left[b], a, right[b]
        top += 2
    return best


@njit()
def witness(P, lo, hi, left, right, c, r, ka, ib, R, t, base, rr, la, lb):
    """Whether least(early) would find a short leaf pair, by one it found
    before: leaves la (of k) and lb (of i) with every node pair on their
    way down from the roots (least's splits) short of base, and the pair
    itself — least would reach it and stop there or sooner. Only a witness:
    False says nothing (walk the trees)."""
    if la < 0:
        return False
    f, g, h, x = np.empty((NS, 3)), np.empty((6, 3)), np.empty((6, 3)), np.empty(3)
    A, nn, w = np.empty((3, 3)), np.empty(3), work()
    sw = spin(R, f, g, h, rr)
    a, b = ka, ib
    while True:
        ca = carry(R, t, c[a], r[a], sw, f, g, h, rr)
        if _judge(P, lo, hi, left, c, r, a, b, R, t, base, rr, ca, x, A, nn, w) >= base:
            return False
        if left[a] < 0 and left[b] < 0:
            return a == la and b == lb
        if _splits_a(left, r, a, b):
            a = left[a] if lo[left[a]] <= lo[la] < hi[left[a]] else right[a]
        else:
            b = left[b] if lo[left[b]] <= lo[lb] < hi[left[b]] else right[b]
