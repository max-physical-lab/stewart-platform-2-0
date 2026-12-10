"""Points against a part's surface (space/heat.py, space/nbrefine.py): the
closest point on its triangles and which side of the surface a point is on.

A surface is its triangles in a tree of spheres (space/nbtree.py build) and,
per triangle in tree order, seven pseudo-normals: its face's, then its
corners' a b c (angle-weighted over every face meeting there), then its edges'
ab bc ca (the sum of the faces sharing it). The sign of a point is the
pseudo-normal of the feature its closest point lies on (Bærentzen & Aanæs
2005): a face normal alone points the wrong way past an edge or a corner.
Corners and edges are welded by position first (render meshes repeat a
vertex per face at a crease). No allocation in the kernels.
"""

from __future__ import annotations

import math

import numpy as np

from source.jitcache import fresh

from . import nbtree
from .ik import njit

fresh(__file__)  # cached kernels keyed to every source they inline (source/jitcache.py)

WELD = 1e-5  # mm: corners this close are one


def unique_rows(X) -> tuple:
    """np.unique(X, axis=0, return_inverse=True) with its sort on the numbers: np.unique's sort of the rows holds the GIL (13–14 ms at 53k
    rows, scratchpad measure); np.lexsort sorts the numbers and releases it. Rows are grouped by their bits, so every row maps to a row
    equal to it bit for bit: -0.0 and 0.0 are two groups here (np.unique merges them), each answered at its own bits. The groups' order
    differs from np.unique's, and no caller's value depends on it."""
    X = np.ascontiguousarray(X)
    o = np.lexsort(X.T[::-1])
    S = X[o]
    B = S.view(f"u{S.dtype.itemsize}")
    new = np.ones(len(S), np.bool_)
    new[1:] = (B[1:] != B[:-1]).any(axis=1)
    inv = np.empty(len(X), np.intp)
    inv[o] = np.cumsum(new) - 1
    return S[new], inv


def surface(V, F) -> tuple:
    """A part's mesh -> (its tree, NT m×7×3 pseudo-normals in the tree's order)."""
    V, F = np.asarray(V, float), np.asarray(F, np.int64)
    _, w = unique_rows(np.round(V / WELD).astype(np.int64))
    W = w.ravel()[F]  # welded corners
    T = V[F]
    n = np.cross(T[:, 1] - T[:, 0], T[:, 2] - T[:, 0])
    L = np.linalg.norm(n, axis=1)
    N = n / np.where(L > 0, L, 1)[:, None]
    NT = np.zeros((len(F), 7, 3))
    NT[:, 0] = N
    vn = np.zeros((W.max() + 1, 3))
    for k in range(3):
        p, q = T[:, (k + 1) % 3] - T[:, k], T[:, (k + 2) % 3] - T[:, k]
        cos = (p * q).sum(1) / np.maximum(np.linalg.norm(p, axis=1) * np.linalg.norm(q, axis=1), 1e-300)
        np.add.at(vn, W[:, k], np.arccos(np.clip(cos, -1, 1))[:, None] * N)
    NT[:, 1:4] = vn[W]
    e = np.sort(np.stack([W, np.roll(W, -1, axis=1)], 2), 2).reshape(-1, 2)  # edges ab bc ca
    _, ei = unique_rows(e)
    en = np.zeros((ei.max() + 1, 3))
    np.add.at(en, ei.ravel(), np.repeat(N, 3, axis=0))
    NT[:, 4:7] = en[ei.ravel()].reshape(-1, 3, 3)
    tree = nbtree.build(V, F)
    return tree, np.ascontiguousarray(NT[tree["order"]])


def pack(surfaces: list) -> tuple:
    """Surfaces flat: (pts, lo, hi, left, right, c, r, root per surface, NT)."""
    return (*nbtree.pack([s[0] for s in surfaces]), np.ascontiguousarray(np.concatenate([s[1] for s in surfaces])))


@njit(inline="always")
def _tri(px, py, pz, P, k, out):
    """Triangle P[k:k+3]'s point closest to p -> out; (squared distance, its
    feature: 0 the face, 1 2 3 the corners a b c, 4 5 6 the edges ab bc ca)."""
    ax, ay, az, bx, by, bz = P[k, 0], P[k, 1], P[k, 2], P[k + 1, 0], P[k + 1, 1], P[k + 1, 2]
    cx, cy, cz = P[k + 2, 0], P[k + 2, 1], P[k + 2, 2]
    abx, aby, abz, acx, acy, acz = bx - ax, by - ay, bz - az, cx - ax, cy - ay, cz - az
    d1 = abx * (px - ax) + aby * (py - ay) + abz * (pz - az)
    d2 = acx * (px - ax) + acy * (py - ay) + acz * (pz - az)
    d3 = abx * (px - bx) + aby * (py - by) + abz * (pz - bz)
    d4 = acx * (px - bx) + acy * (py - by) + acz * (pz - bz)
    d5 = abx * (px - cx) + aby * (py - cy) + abz * (pz - cz)
    d6 = acx * (px - cx) + acy * (py - cy) + acz * (pz - cz)
    va, vb, vc = d3 * d6 - d5 * d4, d5 * d2 - d1 * d6, d1 * d4 - d3 * d2
    if d1 <= 0 and d2 <= 0:
        x, y, z, f = ax, ay, az, 1
    elif d3 >= 0 and d4 <= d3:
        x, y, z, f = bx, by, bz, 2
    elif vc <= 0 and d1 >= 0 and d3 <= 0 and d1 > d3:  # (d1 = d3: a degenerate edge, its corner)
        s = d1 / (d1 - d3)
        x, y, z, f = ax + s * abx, ay + s * aby, az + s * abz, 4
    elif d6 >= 0 and d5 <= d6:
        x, y, z, f = cx, cy, cz, 3
    elif vb <= 0 and d2 >= 0 and d6 <= 0 and d2 > d6:
        s = d2 / (d2 - d6)
        x, y, z, f = ax + s * acx, ay + s * acy, az + s * acz, 6
    elif va <= 0 and d4 - d3 >= 0 and d5 - d6 >= 0 and (d4 - d3) + (d5 - d6) > 0:
        s = (d4 - d3) / ((d4 - d3) + (d5 - d6))
        x, y, z, f = bx + s * (cx - bx), by + s * (cy - by), bz + s * (cz - bz), 5
    elif va + vb + vc > 0:
        v, w = vb / (va + vb + vc), vc / (va + vb + vc)
        x, y, z, f = ax + v * abx + w * acx, ay + v * aby + w * acy, az + v * abz + w * acz, 0
    else:  # degenerate: its corner a
        x, y, z, f = ax, ay, az, 1
    out[0], out[1], out[2] = x, y, z
    return (px - x) ** 2 + (py - y) ** 2 + (pz - z) ** 2, f


@njit()
def nearest(P, lo, left, right, c, r, root, NT, px, py, pz, stack, out):
    """The surface under root, from p: its signed distance (< 0 inside: the
    closest feature's pseudo-normal points away from p; inf: no triangle).
    stack: scratch int64."""
    best, tri, feat = math.inf, -1, 0
    stack[0], top = root, 1
    while top:
        top -= 1
        n = stack[top]
        e = math.sqrt((px - c[n, 0]) ** 2 + (py - c[n, 1]) ** 2 + (pz - c[n, 2]) ** 2) - r[n]
        if e > 0 and e * e >= best:
            continue
        if left[n] < 0:
            d2, f = _tri(px, py, pz, P, lo[n], out[1])
            if d2 < best:
                best, tri, feat = d2, lo[n] // 3, f
                out[0, 0], out[0, 1], out[0, 2] = out[1, 0], out[1, 1], out[1, 2]
            continue
        a, b = left[n], right[n]
        da = (px - c[a, 0]) ** 2 + (py - c[a, 1]) ** 2 + (pz - c[a, 2]) ** 2
        db = (px - c[b, 0]) ** 2 + (py - c[b, 1]) ** 2 + (pz - c[b, 2]) ** 2
        if da < db:  # the nearer child first: popped first
            a, b = b, a
        stack[top], stack[top + 1] = a, b
        top += 2
    if tri < 0:
        return math.inf
    g = NT[tri, feat]
    side = g[0] * (px - out[0, 0]) + g[1] * (py - out[0, 1]) + g[2] * (pz - out[0, 2])
    d = math.sqrt(best)
    return -d if side < 0 else d


@njit()
def within(P, lo, left, right, c, r, root, px, py, pz, lim, stack, out):
    """Does the surface under root come within lim of p? out: scratch 2×3, as nearest's."""
    stack[0], top, lim2 = root, 1, lim * lim
    while top:
        top -= 1
        n = stack[top]
        if math.sqrt((px - c[n, 0]) ** 2 + (py - c[n, 1]) ** 2 + (pz - c[n, 2]) ** 2) - r[n] > lim:
            continue
        if left[n] < 0:
            if _tri(px, py, pz, P, lo[n], out[0])[0] <= lim2:
                return True
            continue
        stack[top], stack[top + 1] = left[n], right[n]
        top += 2
    return False
