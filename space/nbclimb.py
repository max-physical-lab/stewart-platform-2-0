"""A convex hull's support point by climbing its vertex graph (space/nbprobe.py's Gilbert steps): the same
vertex as the scan over every vertex (nbgeom._farthest: the first, in vertex order, of those whose height
H·n is the largest), from a warm start (the last step's vertex) in a few neighbours instead of all ~150.

Why it is the scan's vertex: from the start, climb to a strictly higher neighbour while there is one; then
walk the near plateau — every vertex reachable from there through vertices whose height is at least the
best found less TAU (a relative tolerance: ≥ 2ε, ε the rounding of a 3-term dot product, 3u·Σ|H_a n_a|) —
climbing again from any strictly higher vertex met. It stops at the largest height M with no higher vertex
met; among the plateau's vertices of height exactly M, the first. That is the scan's: on a convex polytope
the vertices whose true height is ≥ c induce a connected subgraph (the simplex method's property). The
graph here is qhull's triangulated hull: every facet polygon's boundary edges, so the polytope's, except
where qhull merged near-coplanar facets (its tolerance a few ulps of the coordinates), whose triangulation
may pick another diagonal — heights there differ by about that tolerance, far inside TAU, so the walk
still crosses them (tests/test_space_climb.py checks the facet normals and their adjacent sums, where it
would show). A
vertex of computed height > M, or = M, has true height > M − ε; the vertex the walk is at has true height
≥ M − ε too; so the set {true ≥ M − ε} holds them both, is connected, and its every vertex's computed height
is ≥ M − 2ε ≥ M − TAU: the walk visits them all. Parts whose hull points are not all vertices of the hull
qhull rebuilds from them (a flat part's fallback, space/drift.py hull_points) are scanned, as is a NaN
direction or one that makes the tolerance not finite (an inf component) — the scan's answer then.
tests/test_space_climb.py holds it to the scan."""

from __future__ import annotations

import copy
import math

import numpy as np
from scipy.spatial import ConvexHull, QhullError

from source.jitcache import fresh

from .ik import njit
from .nbgeom import _farthest

fresh(__file__)  # cached kernels keyed to every source they inline (source/jitcache.py)

TAU = 1e-9  # the plateau's tolerance, relative to the largest |height| a direction can give (≫ 2ε ≈ 7e-16)


class Graph:
    """The vertex graphs of hulls H (rows off[p]:off[p+1] part p's, space/drift.py): CSR over H's rows (ptr,
    idx), ok[p] whether part p climbs, hm the largest |coordinate| per axis, and the walk's scratch."""

    def __init__(self, H, off):
        nb: list[set] = [set() for _ in range(len(H))]
        self.ok = np.zeros(len(off) - 1, np.bool_)
        for p in range(len(off) - 1):
            lo, hi = int(off[p]), int(off[p + 1])
            try:
                hull = ConvexHull(H[lo:hi])
            except QhullError:
                continue
            if len(hull.vertices) != hi - lo:
                continue
            self.ok[p] = True
            for a, b, c in hull.simplices + lo:
                nb[a] |= {b, c}
                nb[b] |= {a, c}
                nb[c] |= {a, b}
        self.ptr = np.zeros(len(H) + 1, np.int64)
        self.ptr[1:] = np.cumsum([len(s) for s in nb])
        self.idx = np.array([u for s in nb for u in sorted(s)], np.int64)
        self.hm = np.abs(H).max(0) if len(H) else np.zeros(3)
        self.seen = np.zeros(len(H), np.int64)
        self.stack = np.empty(max(np.diff(off).max(initial=0), 1), np.int64)
        self.stamp = np.zeros(1, np.int64)

    @property
    def args(self) -> tuple:
        return self.ptr, self.idx, self.ok, self.hm, self.seen, self.stack, self.stamp

    def lane(self) -> Graph:
        """The same graphs with scratch of their own (the arrays a climb writes): for a thread of its own."""
        g = copy.copy(self)
        g.seen, g.stack, g.stamp = np.zeros_like(self.seen), np.empty_like(self.stack), np.zeros(1, np.int64)
        return g


@njit(inline="always")
def _h(H, j, n0, n1, n2):
    return H[j, 0] * n0 + H[j, 1] * n1 + H[j, 2] * n2


@njit()
def climb(H, lo, hi, p, j, n0, n1, n2, ptr, idx, ok, hm, seen, stack, stamp):
    """_farthest(H, lo, hi, n) (part p's rows lo..hi−1), climbed from row j (≥ lo, < hi; else scanned)."""
    m = _h(H, j, n0, n1, n2) if lo <= j < hi else math.nan
    if not ok[p] or not m == m:
        return _farthest(H, lo, hi, n0, n1, n2)
    tau = TAU * (abs(n0) * hm[0] + abs(n1) * hm[1] + abs(n2) * hm[2])
    if not math.isfinite(tau):
        return _farthest(H, lo, hi, n0, n1, n2)
    while True:
        while True:  # steepest ascent
            bj, bm = -1, m
            for e in range(ptr[j], ptr[j + 1]):
                u = idx[e]
                x = _h(H, u, n0, n1, n2)
                if x > bm:
                    bj, bm = u, x
            if bj < 0:
                break
            j, m = bj, bm
        stamp[0] += 1
        s = stamp[0]
        seen[j], stack[0], top, best, up = s, j, 1, j, -1
        while top > 0 and up < 0:  # the near plateau
            top -= 1
            a = stack[top]
            for e in range(ptr[a], ptr[a + 1]):
                u = idx[e]
                if seen[u] == s:
                    continue
                x = _h(H, u, n0, n1, n2)
                if x > m:
                    up = u
                    break
                if x >= m - tau:
                    seen[u] = s
                    stack[top] = u
                    top += 1
                    if x == m and u < best:
                        best = u
        if up < 0:
            return best
        j, m = up, _h(H, up, n0, n1, n2)
