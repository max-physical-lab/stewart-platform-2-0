"""A fine triangle's pieces, each against one collision triangle (twin/deflection.py
face_slack): the bound on how far a fine triangle's points lie from the collision
mesh, proved by convexity.

A fine triangle Φ is split by planes (a BSP: the two sides of a cut together are
the piece, so every point of Φ lies in some leaf) into convex polygons σ. Each
leaf takes the collision triangle t (of a candidate set) that minimizes
b = max over σ's vertices v of d(v, t). The distance to one triangle (a convex
set) is a convex function, and σ is its vertices' hull, so every p ∈ σ lies
within b of t: the leaf's bound, whichever triangles are nearer to p.

The cuts only make the bound tight; any cut keeps it sound. The loosest leaf is
cut first, until every leaf's b is within tau of the floor (Φ's farthest node)
or of its own lower bound (its vertices' least distances: no leaf holding them
bounds less), depth cuts down a branch and limit leaves a fine triangle at
most (a leaf left past them keeps its b: sound, looser, counted). The cut parts
the leaf's triangle t from the one nearest to the vertex that makes b: through
their shared edge along the mean of their normals (a point there at height h
over the fold is h/cos(½ fold) from either), or through a shared vertex; not
neighbours, t's edge neighbour nearer to that vertex by tau; a plane that
leaves that vertex on t's side (a cut point lies on its own plane) or takes
less than tau of the leaf, the widest vertex pair's bisector. The candidates
are the fans (triangles sharing a node) of the nodes' nearest triangles,
widened by a greedy walk over fans from a vertex whose candidates all lie past
the floor.
"""

from __future__ import annotations

import math

import numpy as np
from numba import njit

from source.jitcache import fresh

from .nbcover import _dist

fresh(__file__)

VMAX, CMAX, WALK = 32, 512, 64  # a cut's side's vertices (a leaf of m ≤ VMAX/2 gives ≤ 2m: each vertex and
# each edge's crossing, should rounding cross more than two); candidates; a walk's steps
ON = 1e-9  # mm: a vertex this near a cut plane is on it (a cut point: the plane cannot part it)


@njit(cache=True, inline="always")
def _fan(t, T, vstart, vtri, mark, stamp, cand, nc):
    for i in range(3):
        v = T[t, i]
        for k in range(vstart[v], vstart[v + 1]):
            u = vtri[k]
            if mark[u] != stamp and nc < CMAX:
                mark[u] = stamp
                cand[nc] = u
                nc += 1
    return nc


@njit(cache=True, inline="always")
def _shared(T, a, b, out):
    n = 0
    for i in range(3):
        for k in range(3):
            if T[a, i] == T[b, k]:
                out[n] = T[a, i]
                n += 1
    return n


@njit(cache=True)
def _plane(P, m, iv, X, T, N, C, a, b, sh, nu, p0, tau):
    """The cut between collision triangles a (kept on nu's side, unit) and b, into nu, p0;
    False: it does not part the leaf P[:m] with its vertex iv off a's side and more than
    tau of it on a's."""
    k = _shared(T, a, b, sh)
    mx, my, mz = N[a, 0] + N[b, 0], N[a, 1] + N[b, 1], N[a, 2] + N[b, 2]
    mm = math.sqrt(mx * mx + my * my + mz * mz)
    if mm < 1e-12:
        mx, my, mz, mm = N[a, 0], N[a, 1], N[a, 2], 1.0
    mx, my, mz = mx / mm, my / mm, mz / mm
    dx, dy, dz = C[a, 0] - C[b, 0], C[a, 1] - C[b, 1], C[a, 2] - C[b, 2]
    if k >= 2:  # their edge, along the mean normal
        ex, ey, ez = X[sh[1], 0] - X[sh[0], 0], X[sh[1], 1] - X[sh[0], 1], X[sh[1], 2] - X[sh[0], 2]
        nu[0], nu[1], nu[2] = ey * mz - ez * my, ez * mx - ex * mz, ex * my - ey * mx
        p0[:] = X[sh[0]]
    elif k == 1:  # their vertex: the centroids' offset across the mean normal
        w = dx * mx + dy * my + dz * mz
        nu[0], nu[1], nu[2] = dx - w * mx, dy - w * my, dz - w * mz
        p0[:] = X[sh[0]]
    else:
        nu[0], nu[1], nu[2] = dx, dy, dz
        for x in range(3):
            p0[x] = 0.5 * (C[a, x] + C[b, x])
    nn = math.sqrt(nu[0] * nu[0] + nu[1] * nu[1] + nu[2] * nu[2])
    if nn == 0:
        return False
    nu[:] /= nn
    if nu[0] * (C[a, 0] - p0[0]) + nu[1] * (C[a, 1] - p0[1]) + nu[2] * (C[a, 2] - p0[2]) < 0:
        nu[:] = -nu
    pos = False
    for i in range(m):
        pos |= nu[0] * (P[i, 0] - p0[0]) + nu[1] * (P[i, 1] - p0[1]) + nu[2] * (P[i, 2] - p0[2]) > tau
    return pos and nu[0] * (P[iv, 0] - p0[0]) + nu[1] * (P[iv, 1] - p0[1]) + nu[2] * (P[iv, 2] - p0[2]) < -ON


@njit(cache=True)
def _clip(P, m, nu, p0, A, B):
    """P[:m] cut by the plane (nu, p0) into A (s ≥ 0) and B (s ≤ 0), sharing the cut points -> (na, nb)."""
    na = nb = 0
    for i in range(m):
        j = (i + 1) % m
        si = nu[0] * (P[i, 0] - p0[0]) + nu[1] * (P[i, 1] - p0[1]) + nu[2] * (P[i, 2] - p0[2])
        sj = nu[0] * (P[j, 0] - p0[0]) + nu[1] * (P[j, 1] - p0[1]) + nu[2] * (P[j, 2] - p0[2])
        if si >= 0:
            A[na] = P[i]
            na += 1
        if si <= 0:
            B[nb] = P[i]
            nb += 1
        if (si > 0 and sj < 0) or (si < 0 and sj > 0):
            f = si / (si - sj)
            for x in range(3):
                A[na, x] = B[nb, x] = P[i, x] + f * (P[j, x] - P[i, x])
            na += 1
            nb += 1
    return na, nb


@njit(cache=True)
def _leaf(P, m, T, W, vstart, vtri, mark, stamp, cand, nc, D, floor, tau, out):
    """A leaf P[:m]: its distances D to every candidate (widened by a walk from a vertex whose
    candidates all lie past floor + tau) -> nc; out = [kb, b, iv, k2, lb]: the candidate whose
    largest vertex distance b is least, the vertex iv that makes b and its own nearest k2, and
    lb, the largest of the vertices' own least distances (no leaf holding them bounds less)."""
    done = 0
    while True:
        for i in range(m):
            for k in range(done, nc):
                D[i, k] = _dist(P[i, 0], P[i, 1], P[i, 2], W, cand[k])
        done, grown = nc, False
        for i in range(m):
            kb = 0
            for k in range(1, nc):
                if D[i, k] < D[i, kb]:
                    kb = k
            if D[i, kb] <= floor + tau or nc >= CMAX:
                continue
            cur, best = cand[kb], D[i, kb]
            for _ in range(WALK):
                nxt = cur
                for q in range(3):
                    v = T[cur, q]
                    for r in range(vstart[v], vstart[v + 1]):
                        dd = _dist(P[i, 0], P[i, 1], P[i, 2], W, vtri[r])
                        if dd < best:
                            best, nxt = dd, vtri[r]
                if nxt == cur:
                    break
                cur = nxt
                nc0 = nc
                nc = _fan(cur, T, vstart, vtri, mark, stamp, cand, nc)
                grown |= nc > nc0
        if not grown:
            break
    kb, bb = 0, np.inf
    for k in range(nc):
        mk = 0.0
        for i in range(m):
            mk = max(mk, D[i, k])
        if mk < bb:
            kb, bb = k, mk
    iv, lb = 0, 0.0
    for i in range(m):
        if D[i, kb] > D[iv, kb]:
            iv = i
        own = np.inf
        for k in range(nc):
            own = min(own, D[i, k])
        lb = max(lb, own)
    k2 = 0
    for k in range(1, nc):
        if D[iv, k] < D[iv, k2]:
            k2 = k
    out[0], out[1], out[2], out[3], out[4] = kb, bb, iv, k2, lb
    return nc


@njit(cache=True)
def pieces(X, T, W, N, C, vstart, vtri, Y, F, ty, dy, tau, depth, limit, worst, stats):
    """Each fine triangle Y[F[j]] (its nodes' nearest collision triangles ty, at dy) cut into
    at most limit leaves, the loosest first, each leaf's bound b into worst[its triangle] (max).
    X, T: the collision nodes and triangles (W = X[T]; N unit normals, 0 on a sliver; C
    centroids; vstart, vtri: each node's triangles). A leaf is final when b is within tau of
    the floor (Φ's farthest node) or of its own vertices' least distances, or at depth cuts.
    stats: [fine triangles cut, leaves, leaves a limit left past that, largest b − floor]."""
    mark = np.zeros(len(T), np.int64)
    cand = np.empty(CMAX, np.int64)
    D = np.empty((VMAX, CMAX))
    L = np.empty((limit, VMAX, 3))
    cnt, lev = np.empty(limit, np.int64), np.empty(limit, np.int64)
    info = np.empty((limit, 5))
    A, B = np.empty((VMAX, 3)), np.empty((VMAX, 3))
    sh = np.empty(9, np.int64)
    nu, p0 = np.empty(3), np.empty(3)
    for j in range(len(F)):
        a, b, c = F[j, 0], F[j, 1], F[j, 2]
        floor = max(dy[a], dy[b], dy[c])
        if ty[a] == ty[b] and ty[b] == ty[c]:  # one triangle nearest to all three: convex at once
            worst[ty[a]] = max(worst[ty[a]], floor)
            continue
        nc = 0
        for v in (a, b, c):
            nc = _fan(ty[v], T, vstart, vtri, mark, j + 1, cand, nc)
        L[0, 0], L[0, 1], L[0, 2] = Y[a], Y[b], Y[c]
        cnt[0], lev[0], n = 3, 0, 1
        nc = _leaf(L[0], 3, T, W, vstart, vtri, mark, j + 1, cand, nc, D, floor, tau, info[0])
        while n < limit:
            h, hb = -1, -np.inf  # the loosest leaf not final
            for i in range(n):
                if (
                    info[i, 1] > max(floor, info[i, 4]) + tau
                    and lev[i] < depth
                    and 2 * cnt[i] <= VMAX
                    and info[i, 1] > hb
                ):
                    h, hb = i, info[i, 1]
            if h < 0:
                break
            P, m = L[h], cnt[h]
            kb, iv, k2 = int(info[h, 0]), int(info[h, 2]), int(info[h, 3])
            if _shared(T, cand[kb], cand[k2], sh) < 2:  # not neighbours: kb's edge neighbour nearer by tau
                ks = kb
                for k in range(nc):
                    if (
                        _shared(T, cand[kb], cand[k], sh) == 2
                        and _dist(P[iv, 0], P[iv, 1], P[iv, 2], W, cand[k]) < info[h, 1] - tau
                    ):
                        ks = k
                        break
                k2 = ks
            if k2 == kb or not _plane(P, m, iv, X, T, N, C, cand[kb], cand[k2], sh, nu, p0, tau):
                u, w, far = 0, 1, -1.0  # the widest vertex pair's bisector
                for i in range(m):
                    for k in range(i + 1, m):
                        e = (P[i, 0] - P[k, 0]) ** 2 + (P[i, 1] - P[k, 1]) ** 2 + (P[i, 2] - P[k, 2]) ** 2
                        if e > far:
                            u, w, far = i, k, e
                for x in range(3):
                    nu[x], p0[x] = P[w, x] - P[u, x], 0.5 * (P[u, x] + P[w, x])
            na, nb = _clip(P, m, nu, p0, A, B)
            d = lev[h] + 1
            L[h, :na], cnt[h], lev[h] = A[:na], na, d
            L[n, :nb], cnt[n], lev[n] = B[:nb], nb, d
            nc = _leaf(L[h], na, T, W, vstart, vtri, mark, j + 1, cand, nc, D, floor, tau, info[h])
            nc = _leaf(L[n], nb, T, W, vstart, vtri, mark, j + 1, cand, nc, D, floor, tau, info[n])
            n += 1
        for i in range(n):
            k, bb = int(info[i, 0]), info[i, 1]
            worst[cand[k]] = max(worst[cand[k]], bb)
            if bb > max(floor, info[i, 4]) + tau:  # left loose by the limit or the depth
                stats[2] += 1
            stats[3] = max(stats[3], bb - floor)
        if n > 1:
            stats[0] += 1
        stats[1] += n
