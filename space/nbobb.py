"""Oriented boxes on the triangle trees (space/nbtree.py): each node's triangles in the box that fits them (the principal axes of their corners,
the extent along each), what the exact mesh queries (space/nbmesh.py) cut a pair of nodes with. A sphere around a long thin triangle holds a
great deal of empty space, and a sphere tree cannot tell two parts a millimetre apart from two that touch (a clamp and the plate: 1.5 s a pair
on spheres alone); a box lies along the part's own shape, and a pair of boxes is told apart by the best of fifteen separating axes (the gap along
any unit axis is a lower bound on the distance between what the boxes hold: Gottschalk's test, as coal's OBB nodes had it).

A node's box is (center, axes as rows, half extents), in the part's own frame; the half extents carry EPS more than the corners reach, so rounding
never cuts a pair that is within."""

from __future__ import annotations

import math

import numpy as np
from numpy.typing import NDArray

from source.jitcache import fresh

from .nbjit import njit

fresh(__file__)  # cached kernels keyed to every source they inline (source/jitcache.py)

EPS = 1e-9  # mm: what a half extent holds beyond the corners (rounding of the corners' projections)
Boxes = tuple[
    NDArray[np.float64], NDArray[np.float64], NDArray[np.float64]
]  # centers n×3, axes n×3×3 (rows), half extents n×3


@njit()
def _fit(P, lo, hi, bc, bA, bh):
    """The box of every node: the corners P[lo[n]:hi[n]] along the principal axes of their covariance."""
    mean, cov, c = np.empty(3), np.empty((3, 3)), np.empty(3)
    for n in range(len(lo)):
        a, b = lo[n], hi[n]
        mean[:] = 0.0
        for j in range(a, b):
            for q in range(3):
                mean[q] += P[j, q]
        mean /= b - a
        cov[:] = 0.0
        for j in range(a, b):
            for p in range(3):
                for q in range(3):
                    cov[p, q] += (P[j, p] - mean[p]) * (P[j, q] - mean[q])
        _, V = np.linalg.eigh(cov)
        c[:] = 0.0
        for k in range(3):
            mn, mx = math.inf, -math.inf
            for j in range(a, b):
                s = P[j, 0] * V[0, k] + P[j, 1] * V[1, k] + P[j, 2] * V[2, k]
                mn, mx = min(mn, s), max(mx, s)
            for q in range(3):
                bA[n, k, q] = V[q, k]
                c[q] += (mn + mx) / 2 * V[q, k]
            bh[n, k] = (mx - mn) / 2 + EPS
        for q in range(3):
            bc[n, q] = c[q]


def fit(P, lo, hi) -> Boxes:
    """The boxes of nodes lo, hi over the corners P (a part's tree, or every part's packed: nbtree.pack)."""
    n = len(lo)
    bc, bA, bh = np.empty((n, 3)), np.empty((n, 3, 3)), np.empty((n, 3))
    _fit(P, lo, hi, bc, bA, bh)
    return bc, bA, bh


def of(tree: dict) -> dict:
    """tree (nbtree.build) with its nodes' boxes: bc, bA, bh."""
    bc, bA, bh = fit(tree["pts"], tree["lo"], tree["hi"])
    return {**tree, "bc": bc, "bA": bA, "bh": bh}


def pack(trees: list) -> Boxes:
    """The boxes of every part's tree (of), flat in the order nbtree.pack lays the nodes."""
    return (
        np.ascontiguousarray(np.concatenate([t["bc"] for t in trees])),
        np.ascontiguousarray(np.concatenate([t["bA"] for t in trees])),
        np.ascontiguousarray(np.concatenate([t["bh"] for t in trees])),
    )


@njit(inline="always")
def _sep(L, d, Ap, Bb, ha, hb):
    """The gap along the unit axis L between box a (its axes Ap, half extents ha) and box b (Bb, hb), centers d apart: the distance of their
    projections' centers less the two radii (< 0: they overlap along L)."""
    g = abs(d[0] * L[0] + d[1] * L[1] + d[2] * L[2])
    for k in range(3):
        g -= ha[k] * abs(Ap[k, 0] * L[0] + Ap[k, 1] * L[1] + Ap[k, 2] * L[2])
        g -= hb[k] * abs(Bb[k, 0] * L[0] + Bb[k, 1] * L[1] + Bb[k, 2] * L[2])
    return g


@njit()
def gap(R, t, bc, bA, bh, a, b, cut, s):
    """A lower bound on the distance between what box a (of k, carried by R, t) and box b (of i) hold: the best gap of the fifteen separating
    axes (the faces' of each, the nine of their edges' cross products), stopping at the first that passes `cut`. s: scratch (15)."""
    d, Ap, L = s[0:3], s[3:12].reshape(3, 3), s[12:15]
    for q in range(3):
        d[q] = R[q, 0] * bc[a, 0] + R[q, 1] * bc[a, 1] + R[q, 2] * bc[a, 2] + t[q] - bc[b, q]
        for i in range(3):
            Ap[i, q] = R[q, 0] * bA[a, i, 0] + R[q, 1] * bA[a, i, 1] + R[q, 2] * bA[a, i, 2]
    best = -math.inf
    for i in range(3):
        best = max(best, _sep(Ap[i], d, Ap, bA[b], bh[a], bh[b]), _sep(bA[b, i], d, Ap, bA[b], bh[a], bh[b]))
    if best > cut:
        return best
    for i in range(3):
        for j in range(3):
            u, v = Ap[i], bA[b, j]
            L[0], L[1], L[2] = u[1] * v[2] - u[2] * v[1], u[2] * v[0] - u[0] * v[2], u[0] * v[1] - u[1] * v[0]
            n2 = L[0] * L[0] + L[1] * L[1] + L[2] * L[2]
            if n2 < 1e-12:  # parallel axes: the faces' axes say it
                continue
            L /= math.sqrt(n2)
            best = max(best, _sep(L, d, Ap, bA[b], bh[a], bh[b]))
            if best > cut:
                return best
    return best
