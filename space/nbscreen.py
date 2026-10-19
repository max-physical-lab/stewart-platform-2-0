"""The probe's cheap certificates under the error ball, compiled (space/probe.py
_scan, space/drift.py): per mesh pair in order, its memory less its motion,
the slab along its remembered axis, the pieces' bound, then Gilbert's axis
and its slab — numba calls of the same kernels the Python chain made one by
one (~4 µs of overhead each, 150 pairs a probe), so the same values: a pair
they clear is cleared as before, and the first pair they do not is handed
back with its `more` for the meshes (coal's distance, the triangle trees).
The memory is written as _test wrote it (the axis, the slab's gap, k's
placement in i's frame), but that placement now in scalar sums (numpy's
matmul sums in another order): the memory only skips work (space/probe.py),
so no verdict changes with it.
"""

from __future__ import annotations

import math

import numpy as np

from source.jitcache import fresh

from .ik import njit
from .nbfall import NS, _dot
from .nbgeom import _mtv, separate, slab_w, support, within_w, work

fresh(__file__)  # cached kernels keyed to every source they inline (source/jitcache.py)


@njit()
def scratch():
    """Per-probe scratch: k in i's frame, i in k's (NS states), the axis, the slabs' and bounds' work."""
    return np.empty((NS, 3, 3)), np.empty((NS, 3)), np.empty((NS, 3, 3)), np.empty((NS, 3)), np.empty(3), work()


@njit()
def rel_into(R, t, i, k, Rr, tr, d, lo, hi):
    """nbgeom.rel at states lo..hi−1 into Rr, tr (the same sums): k's placement in i's frame."""
    for s in range(lo, hi):
        A, B = R[s, i], R[s, k]
        for a in range(3):
            for b in range(3):
                Rr[s, a, b] = A[0, a] * B[0, b] + A[1, a] * B[1, b] + A[2, a] * B[2, b]
            d[a] = t[s, k, a] - t[s, i, a]
        _mtv(A, d, tr[s])


@njit()
def gap(H, off, i, k, axis, R, t, m):
    """nbgeom.slab's first value (the gap along axis at this placement of k
    in i's frame; the same sums as lowest's `here`) without the fall over
    the ball; m scratch 3."""
    _mtv(R, axis, m)
    tau = _dot(axis, t)
    here = math.inf
    for j in range(off[k], off[k + 1]):
        here = min(here, H[j, 0] * m[0] + H[j, 1] * m[1] + H[j, 2] * m[2] + tau)
    return here - support(H, off[i], off[i + 1], axis[0], axis[1], axis[2])


@njit()
def inverse_into(R, t, Ri, ti):
    """nbgeom.inverse into Ri, ti (the same sums)."""
    for s in range(R.shape[0]):
        for a in range(3):
            for b in range(3):
                Ri[s, a, b] = R[s, b, a]
        _mtv(R[s], t[s], ti[s])
        for a in range(3):
            ti[s, a] = -ti[s, a]


@njit()
def screen(order, start, I, K, base, far, pad, rr, R, t, H, off, pc, pr, pn, gilbert,
           seen_d, seen_ax, seen_R, seen_t, more, w):
    """From order[start] on (pair indices; base, far per entry): the first
    pair the cheap certificates do not clear -> its position (len(order):
    none), with more[position] its pieces' bound. Memory written as _test
    writes it. R, t: the ball's states × parts; rr: each part's ratio."""
    Rr, tr, Ri, ti, d, wk = w
    for at in range(start, len(order)):
        n, b, fa = order[at], base[at], far[at]
        i, k = I[n], K[n]
        full = b + pad[i] + pad[k]
        if fa >= full:
            continue
        rel_into(R, t, i, k, Rr, tr, d, 0, 1)  # the pose's state first: the remembered axis's gap needs no more
        has = not math.isnan(seen_ax[n, 0])
        s0 = -math.inf
        if has:
            s0 = gap(H, off, i, k, seen_ax[n], Rr[0], tr[0], d)
            if s0 >= full:
                continue
        rel_into(R, t, i, k, Rr, tr, d, 1, R.shape[0])
        r = max(rr[i], rr[k])
        # more = min(pads, k's pieces in i's frame, i's in k's): the pair is clear if far or s0 ≥ base + more,
        # i.e. (b + · is monotone) if one of them ≥ b + any of the three (b + (pi + pk) is not full's
        # (b + pi) + pk: they differ by an ulp), the second piece bound only if the others do not clear
        top, ps = max(fa, s0), pad[i] + pad[k]
        if top >= b + ps:
            continue
        w1 = within_w(pc, pr, pn, i, k, Rr, tr, b, r, wk)
        if top >= b + w1:
            continue
        inverse_into(Rr, tr, Ri, ti)
        w2 = within_w(pc, pr, pn, k, i, Ri, ti, b, r, wk)
        if top >= b + w2:
            continue
        m = min(ps, w1, w2)
        a, ok = separate(H, off, i, k, Rr[0], tr[0], gilbert)
        if ok:
            h0, h1 = slab_w(H, off, i, k, a, Rr, tr, r, wk)
            seen_d[n] = fa if fa > h0 else h0  # max(h0, far), as Python's max
            seen_ax[n] = a
            seen_R[n], seen_t[n] = Rr[0], tr[0]
            if h0 >= b + m or h1 >= b:
                continue
        more[at] = m
        return at
    return len(order)


@njit()
def far(order, I, K, R, t, c, r, seen_d, seen_R, seen_t, out):
    """Per pair in order: its remembered distance less how far part k (its
    sphere c, r) has moved in i's frame since -> out (−inf: nothing
    remembered). A lower bound on the distance now (the turn's chord ≤ r·θ;
    5834cd7 summed it in numpy, in another order: the memory only skips work)."""
    for at in range(len(order)):
        n = order[at]
        i, k = I[n], K[n]
        A, B, Rm, tm = R[i], R[k], seen_R[n], seen_t[n]
        tr, e0, e1, e2 = 0.0, 0.0, 0.0, 0.0
        for a in range(3):
            row = 0.0
            for b in range(3):
                x = A[0, a] * B[0, b] + A[1, a] * B[1, b] + A[2, a] * B[2, b]  # (Aᵀ·B)[a, b]
                tr += x * Rm[a, b]
                row += (x - Rm[a, b]) * c[k, b]
            dt = A[0, a] * (t[k, 0] - t[i, 0]) + A[1, a] * (t[k, 1] - t[i, 1]) + A[2, a] * (t[k, 2] - t[i, 2])
            v = row + dt - tm[a]
            if a == 0:
                e0 = v
            elif a == 1:
                e1 = v
            else:
                e2 = v
        d = math.sqrt(e0 * e0 + e1 * e1 + e2 * e2) + r[k] * math.acos(min(1.0, max(-1.0, (tr - 1) / 2)))
        o = seen_d[n] - d
        out[at] = -math.inf if math.isnan(o) else o
