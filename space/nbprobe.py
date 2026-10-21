"""The fast mesh test's pair loop in one kernel (space/probe.py fast): per
candidate pair, cheapest certificate first, each a lower bound on the pair's
distance anywhere in the error ball (space/drift.py):
  the two whole spheres, k's carried in i's frame (the trees' root test);
  the slab along the hulls' Gilbert axis (started from the spheres'
  centers): its gap here less how far k's whole sphere is carried, its own
  lower bound over the ball (vertex by vertex), its gap less the pieces'
  closure;
  the triangle trees (space/nbtree.py least), which decide;
before them all, a pair with a two-joint clearance table (space/clearance.py)
whose cells over the joints' swing all clear its base.
The first pair none clears is the stop. One call per probe: the per-call
overhead of the kernels it chains (~2 µs each, 216 pairs × 3 calls a probe)
was most of the Python loop's cost.
"""

from __future__ import annotations

import math

import numpy as np

from source.jitcache import fresh

from .ik import njit
from .nbclear import clear
from .nbclimb import climb
from .nbfall import NS
from .nbgeom import _farthest, _mv, _mtv, carry, inverse, lowest, spin, support, within
from .nbtree import least

fresh(__file__)  # cached kernels keyed to every source they inline (source/jitcache.py)

REFINE = 400  # Gilbert steps more for a pair its first ones leave short


@njit()
def _rel(R, t, i, k, Rr, tr, d):
    """k's placement in i's frame per state, into Rr, tr (nbgeom.rel without allocating)."""
    for s in range(R.shape[0]):
        A, B = R[s, i], R[s, k]
        for a in range(3):
            for b in range(3):
                Rr[s, a, b] = A[0, a] * B[0, b] + A[1, a] * B[1, b] + A[2, a] * B[2, b]
            d[a] = t[s, k, a] - t[s, i, a]
        for a in range(3):
            tr[s, a] = A[0, a] * d[0] + A[1, a] * d[1] + A[2, a] * d[2]


@njit()
def _start(H, off, i, k, R, t, v, b, m, jj):
    """v (a direction from i to k) -> the support point of the hulls' difference along −v (a point of it);
    jj: its two vertices (i's, k's), Gilbert's warm start."""
    _mtv(R, v, m)
    jb = _farthest(H, off[k], off[k + 1], -m[0], -m[1], -m[2])
    ja = _farthest(H, off[i], off[i + 1], v[0], v[1], v[2])
    jj[0], jj[1] = ja, jb
    _mv(R, H[jb], b)
    for a in range(3):
        v[a] = b[a] + t[a] - H[ja, a]


@njit()
def _gilbert(H, off, i, k, R, t, v, steps, w, b, m, axis, jj, G):
    """Gilbert's algorithm on the hulls' difference (k at R, t in i's frame),
    on from v (a point of it, updated) -> found; axis: v's direction. Each
    support point climbed from the last step's vertices jj (space/nbclimb.py:
    the scan's vertex; G its graph's args), left in jj."""
    ptr, idx, ok, hm, seen, stack, stamp = G
    for _ in range(steps):
        _mtv(R, v, m)
        jb = climb(H, off[k], off[k + 1], k, jj[1], -m[0], -m[1], -m[2], ptr, idx, ok, hm, seen, stack, stamp)
        ja = climb(H, off[i], off[i + 1], i, jj[0], v[0], v[1], v[2], ptr, idx, ok, hm, seen, stack, stamp)
        jj[0], jj[1] = ja, jb
        _mv(R, H[jb], b)
        for a in range(3):
            w[a] = b[a] + t[a] - H[ja, a]
        vv = v[0] * v[0] + v[1] * v[1] + v[2] * v[2]
        if vv - (v[0] * w[0] + v[1] * w[1] + v[2] * w[2]) <= 1e-12 * vv:
            break
        d0, d1, d2 = w[0] - v[0], w[1] - v[1], w[2] - v[2]
        u = max(0.0, min(1.0, -(v[0] * d0 + v[1] * d1 + v[2] * d2) / (d0 * d0 + d1 * d1 + d2 * d2)))
        v[0], v[1], v[2] = v[0] + u * d0, v[1] + u * d1, v[2] + u * d2
        if v[0] * v[0] + v[1] * v[1] + v[2] * v[2] < 1e-18:
            return False
    n = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    if n < 1e-9:
        return False
    axis[0], axis[1], axis[2] = v[0] / n, v[1] / n, v[2] / n
    return True


@njit()
def _gap(H, off, i, k, v, R, t, m):
    """The slab's gap here: k's hull (at R, t) less i's along v."""
    _mtv(R, v, m)
    tau = v[0] * t[0] + v[1] * t[1] + v[2] * t[2]
    low = math.inf
    for j in range(off[k], off[k + 1]):
        low = min(low, H[j, 0] * m[0] + H[j, 1] * m[1] + H[j, 2] * m[2])
    return low + tau - support(H, off[i], off[i + 1], v[0], v[1], v[2])


@njit()
def _slab(H, off, i, k, v, steps, Rr, tr, rr, moves, b, w, y, m, ax, jj, G):
    """Gilbert on from v (`steps`), then the slab along its axis clears the pair
    at b: its gap here less how far k is carried, or its own lower bound over
    the ball -> (cleared, gap here; -inf: no axis)."""
    if not _gilbert(H, off, i, k, Rr[0], tr[0], v, steps, w, y, m, ax, jj, G):
        return False, -math.inf
    gap = _gap(H, off, i, k, ax, Rr[0], tr[0], m)
    if gap - moves >= b:
        return True, gap
    low = lowest(H, off[k], off[k + 1], ax, Rr, tr, rr)[1] - support(H, off[i], off[i + 1], ax[0], ax[1], ax[2])
    return low >= b, gap


@njit()
def first(order, I, K, base, R, t, rrp, pad, cw, rw, H, off, pc, pr, pn,
          TP, Tlo, Thi, Tl, Tr, Tc, Trad, roots, nodes, eps, steps,
          tab, tj, tbase, troot, tchild, sn, sa, sb, ss, q, dq, G):
    """Index into `order` (pair indices) of the first pair no certificate
    clears at its base (base[pair]), or -1. R, t: states×parts placements;
    rrp, pad: each part's ratio and carried whole sphere (space/drift.py at);
    nodes: each part's tree's node count (Drift.nodes); H, off and the trees
    a part's certificate's, eps[part] how far its mesh lies from it (a
    certificate's bound less eps[i] + eps[k]: one on the meshes); tab … ss: the
    clearance tables (space/cleartables.py Tables.args); q, dq: the joints at
    the pose and their swing over the ball (6×6 rad); G: the certificate
    hulls' graphs (space/nbclimb.py Graph.args)."""
    Rr, tr = np.empty((NS, 3, 3)), np.empty((NS, 3))
    f, g, h, x, d = np.empty((NS, 3)), np.empty((6, 3)), np.empty((6, 3)), np.empty(3), np.empty(3)
    v, w, y, m, ax = np.empty(3), np.empty(3), np.empty(3), np.empty(3), np.empty(3)
    leaf, jj = np.empty(2, np.int64), np.empty(2, np.int64)  # least's stop (unused here); Gilbert's vertices
    for j in range(len(order)):
        n = order[j]
        i, k, b = I[n], K[n], base[n]
        tn = tab[n]
        if tn >= 0 and b <= tbase[tn]:
            la, ja, lb, jb = tj[tn, 0], tj[tn, 1], tj[tn, 2], tj[tn, 3]
            if clear(troot[tn], tchild, q[la, ja], q[lb, jb], dq[la, ja], dq[lb, jb], sn, sa, sb, ss):
                continue
        rr = max(rrp[i], rrp[k])
        _rel(R, t, i, k, Rr, tr, d)
        sw = spin(Rr, f, g, h, rr)
        _mv(Rr[0], cw[k], x)
        e0, e1, e2 = x[0] + tr[0, 0] - cw[i, 0], x[1] + tr[0, 1] - cw[i, 1], x[2] + tr[0, 2] - cw[i, 2]
        moves = carry(Rr, tr, cw[k], rw[k], sw, f, g, h, rr)  # any point of k, relative to i
        if not math.isfinite(moves):  # a NaN pose or ratio certifies nothing
            return j
        if math.sqrt(e0 * e0 + e1 * e1 + e2 * e2) - rw[i] - rw[k] - moves >= b:
            continue
        v[0], v[1], v[2] = e0, e1, e2
        be = b + (eps[i] + eps[k])  # the certificates' base: their bound less the eps is the meshes'
        _start(H, off, i, k, Rr[0], tr[0], v, y, m, jj)
        ok, gap = _slab(H, off, i, k, v, steps, Rr, tr, rr, moves, be, w, y, m, ax, jj, G)
        if not ok and gap > -math.inf:  # a tight pair: Gilbert converges further (it zig-zags between parallel faces)
            ok, gap = _slab(H, off, i, k, v, REFINE, Rr, tr, rr, moves, be, w, y, m, ax, jj, G)
        if ok:
            continue
        if gap > -math.inf:
            Ri, ti = inverse(Rr, tr)
            more = min(pad[i] + pad[k], within(pc, pr, pn, i, k, Rr, tr, b, rr), within(pc, pr, pn, k, i, Ri, ti, b, rr))
            if gap >= be + more:
                continue
        if least(TP, Tlo, Thi, Tl, Tr, Tc, Trad, roots[k], roots[i], Rr, tr, be, True, rr, nodes[k], leaf) >= be:
            continue
        return j
    return -1


@njit()
def boxed(R, t, corners, grow, I, K, among, out) -> int:
    """Collider.candidates in one pass: pairs `among` whose world boxes, each
    grown by grow[part], overlap -> out[:count] (pair indices, in order)."""
    n = len(R)
    lo, hi = np.empty((n, 3)), np.empty((n, 3))
    for p in range(n):
        for a in range(3):
            lo[p, a], hi[p, a] = math.inf, -math.inf
        for c in range(8):
            for a in range(3):
                x = R[p, a, 0] * corners[p, c, 0] + R[p, a, 1] * corners[p, c, 1] + R[p, a, 2] * corners[p, c, 2] + t[p, a]
                lo[p, a], hi[p, a] = min(lo[p, a], x), max(hi[p, a], x)
        for a in range(3):
            lo[p, a] -= grow[p]
            hi[p, a] += grow[p]
    m = 0
    for j in range(len(among)):
        q = among[j]
        i, k = I[q], K[q]
        if lo[i, 0] <= hi[k, 0] and lo[k, 0] <= hi[i, 0] and lo[i, 1] <= hi[k, 1] and lo[k, 1] <= hi[i, 1] \
                and lo[i, 2] <= hi[k, 2] and lo[k, 2] <= hi[i, 2]:
            out[m] = q
            m += 1
    return m
