"""Refine the facets of several meshes near something (space/heat.py) under
one facet budget (was web/control/refine.js): every facet is cut until no
edge is longer than `res`. The largest piece of all the meshes goes first,
so when the budget runs out every mesh is left at the same resolution. A
piece is dropped as soon as keep() says nothing near it matters.

Slivers (CAD strips run 0.5 × 99 mm) are cut across their length only. A
flat cap (one long edge, the apex just off its middle) is bisected there into
two tapering slivers; cutting it into four would keep it a cap, 4^k pieces.
A tapering sliver (two long edges, one short) is the hard one with triangles
alone: halving it leaves a half-size sliver and a trapezoid, whose two
triangles taper again, 3^k pieces. Here the trapezoid stays one piece, a
band, halved along its length (2^k) until it is no longer than it is wide.
Compact facets are cut into four.
"""

from __future__ import annotations

import heapq
from itertools import count

import numpy as np

FLAT = 0.25  # height / longest edge below which a facet is a sliver, not compact


def _d(a, b) -> float:
    return float(np.linalg.norm(a - b))


def _longest(t) -> float:
    return max(_d(t[0], t[1]), _d(t[1], t[2]), _d(t[2], t[0]))


def triangles(p) -> list:
    """A piece: a triangle (a, b, c) or a band (u0, v0, v1, u1), same winding:
    ends u0u1 and v0v1, long sides u0v0 and u1v1; its triangles."""
    return [p] if len(p) == 3 else [(p[0], p[1], p[2]), (p[0], p[2], p[3])]


def split(p, edge: float) -> list:
    """The pieces a piece is cut into."""
    mid = lambda a, b: (a + b) / 2  # noqa: E731
    if len(p) == 4:
        u0, v0, v1, u1 = p
        if max(_d(u0, v0), _d(u1, v1)) <= max(_d(u0, u1), _d(v0, v1)):  # as short as wide: its triangles
            return triangles(p)
        m0, m1 = mid(u0, v0), mid(u1, v1)
        return [(u0, m0, m1, u1), (m0, v0, v1, m1)]
    a, b, c = p
    edges = [_d(a, b), _d(b, c), _d(c, a)]
    cut = [e > edge / 2 for e in edges]
    turn = lambda k: [(a, b, c), (b, c, a), (c, a, b)][k]  # noqa: E731 — the k-th edge (ab, bc, ca) first
    n = sum(cut)
    if n == 2:  # tapering (two long edges, apex x): a half-size copy at the apex and a band
        x, y, z = turn((cut.index(False) + 2) % 3)
        m1, m2 = mid(x, y), mid(z, x)
        return [(x, m1, m2), (m1, y, z, m2)]
    height = float(np.linalg.norm(np.cross(b - a, c - a))) / edge
    if n == 3 and height > FLAT * edge:  # compact: into four
        ab, bc, ca = mid(a, b), mid(b, c), mid(c, a)
        return [(a, ab, ca), (ab, b, bc), (ca, bc, c), (ab, bc, ca)]
    x, y, z = turn(edges.index(edge))  # a flat cap: bisect the longest edge
    m = mid(x, y)
    return [(x, m, z), (m, y, z)]


def refine(jobs, res: float, budget: int) -> list:
    """jobs: [(facets n×3×3, keep(tri 3×3, edge) -> bool)] -> per job its final
    facets (m×3×3). At most `budget` facets in all, unless the meshes' own kept
    facets are more."""
    heap, out, tie = [], [[] for _ in jobs], count()
    state = {"final": 0, "pending": 0}  # pending: facets in the heap

    def offer(job, p):
        tris = triangles(p)
        edges = [_longest(t) for t in tris]
        if not any(jobs[job][1](np.array(t), e) for t, e in zip(tris, edges)):
            return
        heapq.heappush(heap, (-max(edges), next(tie), job, p))
        state["pending"] += len(tris)

    for j, (facets, _) in enumerate(jobs):
        for f in facets:
            offer(j, (f[0], f[1], f[2]))
    while heap:
        neg, _, job, p = heapq.heappop(heap)
        edge = -neg
        state["pending"] -= len(p) - 2
        if edge <= res or state["final"] + state["pending"] + 4 > budget:  # past the budget: as it is
            out[job].extend(triangles(p))
            state["final"] += len(p) - 2
            continue
        for q in split(p, edge):
            offer(job, q)
    return [np.array(o, float).reshape(-1, 3, 3) for o in out]
