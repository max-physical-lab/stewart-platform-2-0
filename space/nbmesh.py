"""Exact mesh queries on the triangle trees (space/nbtree.py): the collider's three questions and the depth's, compiled, no GIL.

    nearest(…, cap, early)   the least distance between two meshes up to `cap` and its two closest points (early: any pair within cap
                             stops it: the boolean `within`)
    touching(…, eps, out)    every pair of triangles within eps of each other (the contact candidates: space/tritri.py decides them)
    to_points(…, X)          each point's distance to a mesh

Meshes are trees of spheres over single triangles (nbtree.build: median splits, LEAF = 1), a part's tree in its own frame; two parts are
asked with k carried into i's frame (R, t). Two nodes whose spheres are more than `best` apart hold no closer pair: the walk is a branch
and bound that takes the nearer child first, so `best` falls fast. Two triangles' distance is exact (Ericson 5.1.9: the nine edge pairs and
six corners against the other face; where they cross, 0: a crossing leaves no corner or edge close, so the planes are tried first). What
it replaces, coal's OBBRSS distance and collide, had the same answers (tests/test_nbmesh.py compares them; tools/colliderproof.py on
a hundred thousand poses): coal held the GIL, built its own BVH of every part (~278 MB of C++ heap a process, not mappable) beside these trees
(mapped read-only from one copy per machine: source/arrays.py), and was the reason walks took a process each.
"""

from __future__ import annotations

import math

import numpy as np

from source.jitcache import fresh

from .nbgeom import _mv
from . import nbobb
from .nbjit import njit
from .nbtri import pt_tri, seg_seg

fresh(__file__)  # cached kernels keyed to every source they inline (source/jitcache.py)

EPS = 1e-6  # mm: two triangles this close are candidates for a contact (space/tritri.py ON, TOUCH: a segment it takes is of two triangles that cross)
SCRATCH = 15  # floats of a query's scratch (nbobb.gap)
STACK = 256  # node pairs: a pair's walk holds at most both trees' depths (≈ 2·log₂ m)


@njit(inline="always")
def _dot(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


@njit()
def _side(P, a, b, c, out):
    """Signed distances (unnormalised: along the face's normal) of triangle P's corners to the plane of a, b, c -> out; whether the face
    has an area."""
    n0 = (b[1] - a[1]) * (c[2] - a[2]) - (b[2] - a[2]) * (c[1] - a[1])
    n1 = (b[2] - a[2]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[2] - a[2])
    n2 = (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0])
    for j in range(3):
        out[j] = (P[j, 0] - a[0]) * n0 + (P[j, 1] - a[1]) * n1 + (P[j, 2] - a[2]) * n2
    return n0 * n0 + n1 * n1 + n2 * n2 > 0.0


@njit()
def _inside(x, a, b, c):
    """x (on the plane of a, b, c) in the closed triangle: the same side of its three edges."""
    s0 = s1 = s2 = 0.0
    for q in range(3):
        u, v = (a, b, c)[q], (b, c, a)[q]
        e0, e1, e2 = v[0] - u[0], v[1] - u[1], v[2] - u[2]
        f0, f1, f2 = x[0] - u[0], x[1] - u[1], x[2] - u[2]
        g = (e1 * f2 - e2 * f1, e2 * f0 - e0 * f2, e0 * f1 - e1 * f0)
        w = (
            (b[1] - a[1]) * (c[2] - a[2]) - (b[2] - a[2]) * (c[1] - a[1]),
            (b[2] - a[2]) * (c[0] - a[0]) - (b[0] - a[0]) * (c[2] - a[2]),
            (b[0] - a[0]) * (c[1] - a[1]) - (b[1] - a[1]) * (c[0] - a[0]),
        )
        d = g[0] * w[0] + g[1] * w[1] + g[2] * w[2]
        if q == 0:
            s0 = d
        elif q == 1:
            s1 = d
        else:
            s2 = d
    return (s0 >= 0 and s1 >= 0 and s2 >= 0) or (s0 <= 0 and s1 <= 0 and s2 <= 0)


@njit()
def _pierce(P, ds, T, x):
    """Whether an edge of triangle P (corner distances ds to the plane of T) meets T: the crossing point -> x."""
    for j in range(3):
        k = (j + 1) % 3
        if ds[j] * ds[k] <= 0 and ds[j] != ds[k]:
            u = ds[j] / (ds[j] - ds[k])
            for a in range(3):
                x[a] = P[j, a] + u * (P[k, a] - P[j, a])
            if _inside(x, T[0], T[1], T[2]):
                return True
    return False


@njit()
def _cross(A, B, pa, pb, x):
    """Whether triangles A and B cross (no corner or edge of either need be near: each must straddle the other's plane): the crossing point -> pa, pb."""
    da, db = np.empty(3), np.empty(3)
    if _side(A, B[0], B[1], B[2], da) and _side(B, A[0], A[1], A[2], db):
        if not ((da > 0).all() or (da < 0).all() or (db > 0).all() or (db < 0).all()):
            if _pierce(A, da, B, x) or _pierce(B, db, A, x):
                pa[:] = x
                pb[:] = x
                return True
    return False


@njit()
def tri_dist(A, B, pa, pb, w):
    """Distance between triangles A and B (3×3 corners) -> d, their closest points in pa, pb (where they cross, the crossing point in
    both); w scratch (6) and 4×3 below."""
    best = math.inf
    x, y = w[0:3], w[3:6]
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
    if best > 0.0 and _cross(A, B, pa, pb, x):  # they may cross with no corner or edge near
        return 0.0
    return math.sqrt(best)


@njit()
def _gap(R, t, c, r, bc, bA, bh, a, b, cut, x, sc):
    """A lower bound on any pair of triangles under nodes a (of k, carried by R, t) and b (of i): the spheres' distance less their radii, and where
    that is not past `cut`, the boxes' (nbobb.gap)."""
    _mv(R, c[a], x)
    e0, e1, e2 = x[0] + t[0] - c[b, 0], x[1] + t[1] - c[b, 1], x[2] + t[2] - c[b, 2]
    g = math.sqrt(e0 * e0 + e1 * e1 + e2 * e2) - r[a] - r[b]
    if g > cut:
        return g
    return max(g, nbobb.gap(R, t, bc, bA, bh, a, b, cut, sc))


@njit(inline="always")
def _leaf_k(P, lo, R, t, a, A, x):
    """Leaf a's triangle of k carried into i's frame -> A."""
    for j in range(3):
        _mv(R, P[lo[a] + j], x)
        for q in range(3):
            A[j, q] = x[q] + t[q]


@njit()
def _push_near(left, right, R, t, c, r, bc, bA, bh, a, b, best, stack, top, x, sc):
    """Split the larger of the node pair (a, b) and push the child pairs that may hold a pair within best, the nearer on top (popped first)
    -> the new top."""
    la, lb = left[a] < 0, left[b] < 0
    split_a = lb or (not la and r[a] >= r[b])
    n0, n1 = (left[a], right[a]) if split_a else (left[b], right[b])
    if split_a:
        g0, g1 = _gap(R, t, c, r, bc, bA, bh, n0, b, best, x, sc), _gap(R, t, c, r, bc, bA, bh, n1, b, best, x, sc)
    else:
        g0, g1 = _gap(R, t, c, r, bc, bA, bh, a, n0, best, x, sc), _gap(R, t, c, r, bc, bA, bh, a, n1, best, x, sc)
    if g0 > g1:
        n0, n1, g0, g1 = n1, n0, g1, g0
    for n, g in ((n1, g1), (n0, g0)):
        if g <= best:
            stack[top, 0], stack[top, 1] = (n, b) if split_a else (a, n)
            top += 1
    return top


@njit()
def nearest(P, lo, hi, left, right, c, r, bc, bA, bh, ka, ib, R, t, cap, early, pa, pb):
    """Trees ka (k's root, carried into i's frame by R, t) and ib (i's, held; trees packed by nbtree.pack: P, lo … r) -> the least distance of
    a triangle of k to a triangle of i, if it is at most cap (else inf); pa on k, pb on i, both in i's frame (0, and the crossing point:
    where they cross). early: the first pair within cap ends it (then the distance is only that pair's)."""
    best, found = cap, False
    stack = np.empty((STACK, 2), np.int64)
    x, A, w, qa, qb, sc = np.empty(3), np.empty((3, 3)), np.empty(6), np.empty(3), np.empty(3), np.empty(SCRATCH)
    stack[0, 0], stack[0, 1], top = ka, ib, 1
    while top:
        top -= 1
        a, b = stack[top, 0], stack[top, 1]
        if _gap(R, t, c, r, bc, bA, bh, a, b, best, x, sc) > best:
            continue
        if left[a] >= 0 or left[b] >= 0:
            top = _push_near(left, right, R, t, c, r, bc, bA, bh, a, b, best, stack, top, x, sc)
            continue
        _leaf_k(P, lo, R, t, a, A, x)
        d = tri_dist(A, P[lo[b] : hi[b]], qa, qb, w)
        if d < best or (not found and d <= best):
            best, found = d, True
            pa[:] = qa
            pb[:] = qb
            if early or d <= 0.0:
                return best
    return best if found else math.inf


@njit()
def touching(P, lo, hi, left, right, c, r, bc, bA, bh, ka, ib, R, t, eps, out):
    """Every pair of triangles (k's, i's) within eps -> how many; the first len(out) as the corner offsets of their leaves (out[n] = (k's
    lo, i's lo), in tree order). More than len(out): asked again with room for the count."""
    n = 0
    stack = np.empty((STACK, 2), np.int64)
    x, A, w, qa, qb, sc = np.empty(3), np.empty((3, 3)), np.empty(6), np.empty(3), np.empty(3), np.empty(SCRATCH)
    stack[0, 0], stack[0, 1], top = ka, ib, 1
    while top:
        top -= 1
        a, b = stack[top, 0], stack[top, 1]
        if _gap(R, t, c, r, bc, bA, bh, a, b, eps, x, sc) > eps:
            continue
        la, lb = left[a] < 0, left[b] < 0
        if la and lb:
            _leaf_k(P, lo, R, t, a, A, x)
            if tri_dist(A, P[lo[b] : hi[b]], qa, qb, w) <= eps:
                if n < len(out):
                    out[n, 0], out[n, 1] = lo[a], lo[b]
                n += 1
            continue
        if lb or (not la and r[a] >= r[b]):
            stack[top, 0], stack[top, 1], stack[top + 1, 0], stack[top + 1, 1] = left[a], b, right[a], b
        else:
            stack[top, 0], stack[top, 1], stack[top + 1, 0], stack[top + 1, 1] = a, left[b], a, right[b]
        top += 2
    return n


@njit()
def to_points(P, lo, hi, left, right, c, r, root, X, out):
    """Each point of X (n×3, in the mesh's frame) -> its distance to the mesh of tree `root` (out, filled)."""
    stack = np.empty(STACK, np.int64)
    y = np.empty(3)
    for j in range(len(X)):
        best = math.inf
        stack[0], top = root, 1
        while top:
            top -= 1
            a = stack[top]
            e0, e1, e2 = X[j, 0] - c[a, 0], X[j, 1] - c[a, 1], X[j, 2] - c[a, 2]
            if math.sqrt(e0 * e0 + e1 * e1 + e2 * e2) - r[a] > best:
                continue
            if left[a] < 0:
                d = pt_tri(X[j], P[lo[a]], P[lo[a] + 1], P[lo[a] + 2], y)
                best = min(best, math.sqrt(d))
                continue
            stack[top], stack[top + 1] = left[a], right[a]
            top += 2
        out[j] = best
