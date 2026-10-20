"""catching/plan.py's candidate check (`_meet`) compiled: every candidate
contact (and touch speed) one quintic, sampled until its first broken limit.

Bit for bit the numpy pass it replaced (tests/test_catching_nbmeet.py): the
same operations in the same order, no fastmath (no FMA contraction, no
reassociation); T**3..5 through libm pow (numpy's power for those exponents),
np.interp's formula and branches (`interp`: fused multiply-add, as Apple clang
compiles numpy's C for arm64; numpy's ufuncs are single operations, unfused).
The FMA match is the arm64 (macOS) numpy wheel's: another build may not fuse
(tests/test_catching_nbmeet.py says so at once). The early exit only skips work:
a candidate that breaks one limit is not ok whatever the others read. The
peak acceleration is that of the ok candidates (try_dock's order and report).
"""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import cast

import numpy as np
from llvmlite import ir
from numba import types
from numba.core import cgutils
from numba.extending import intrinsic

from source.jitcache import fresh
from space.nbjit import njit

fresh(__file__)


@intrinsic
def _fma_intrinsic(typingctx, a, b, c):
    """a·b + c rounded once (C's fma; numba has no math.fma)."""
    def codegen(context, builder, signature, args):
        f = cgutils.get_or_insert_function(builder.module, ir.FunctionType(ir.DoubleType(), [ir.DoubleType()] * 3),
                                           "llvm.fma.f64")
        return builder.call(f, args)
    return types.float64(types.float64, types.float64, types.float64), codegen


fma = cast(Callable[[float, float, float], float], _fma_intrinsic)  # numba drops the typingctx argument


@njit(inline="always")
def interp(x, xp, fp, left, right):
    """np.interp at one x (numpy compiled_base.c arr_interp): xp increasing."""
    n = xp.shape[0]
    if x != x:
        return x
    if x > xp[n - 1]:
        return right
    if x < xp[0]:
        return left
    if x == xp[n - 1]:
        return fp[n - 1]
    lo = min(max(int((x - xp[0]) / (xp[1] - xp[0])), 0), n - 2)  # a guess (the grids are uniform), then the
    while lo > 0 and xp[lo] > x:  # one j with xp[j] <= x < xp[j + 1]: numpy's binary search's
        lo -= 1
    while xp[lo + 1] <= x:
        lo += 1
    if xp[lo] == x:
        return fp[lo]
    slope = (fp[lo + 1] - fp[lo]) / (xp[lo + 1] - xp[lo])
    r = fma(slope, x - xp[lo], fp[lo])
    if r != r:
        r = fma(slope, x - xp[lo + 1], fp[lo + 1])
        if r != r and fp[lo] == fp[lo + 1]:
            r = fp[lo]
    return r


@njit(inline="always")
def _ok(t_s, z0, v0, a0, T, T3, T4, T5, da, zk, vk, tk, v, t, zb, vb, dock, lead, ease_a, lin, s2, zg, vg, a_plan,
        z_min, z_max, strike_t):
    """One candidate (end at zk − v·lead with v; touch: then a cruise of `lead` into the contact) -> (ok, peak |acc|)."""
    z1 = zk - v * lead
    if not (z_min <= z1 <= z_max and abs(v) <= interp(z1, zg, vg, 0.0, 0.0)):
        return False, 0.0
    if dock and ease_a == ease_a and not (z1 - abs(v) * (1.875 * abs(v) / ease_a + 0.02) / 2 >= z_min):
        return False, 0.0
    if not dock and not (zk >= z_min and abs(v) <= interp(zk, zg, vg, 0.0, 0.0) and vk < v):
        return False, 0.0
    c2 = a0 / 2
    h = z1 - z0 - v0 * T - a0 * T * T / 2
    dv = v - v0 - a0 * T
    c3 = (20 * h - 8 * dv * T + da * T * T) / (2 * T3)
    c4 = (-30 * h + 14 * dv * T - 2 * da * T * T) / (2 * T4)
    c5 = (12 * h - 6 * dv * T + da * T * T) / (2 * T5)
    pk = 0.0
    S = lin.shape[0]
    for jj in range(S):  # the end first (a contact out of reach fails there), then in order: any order gives
        j = S - 1 if jj == 0 else jj - 1  # the same ok, and the peak is read only where every sample holds
        tau = T * lin[j]
        z = ((((c5 * tau + c4) * tau + c3) * tau + c2) * tau + v0) * tau + z0
        vv = ((((5 * c5 * tau + 4 * c4) * tau + 3 * c3) * tau + 2 * c2) * tau + v0)
        aa = abs(((20 * c5 * tau + 12 * c4) * tau + 6 * c3) * tau + 2 * c2)
        if not (abs(vv) <= interp(z, zg, vg, 0.0, 0.0) and aa <= a_plan and z_min <= z <= z_max):
            return False, 0.0
        x = t_s + tau
        zt = interp(x, t, zb, zb[0], zb[zb.shape[0] - 1])
        thr = (vv - interp(x, t, vb, vb[0], vb[vb.shape[0] - 1])) * strike_t if vv > 0 else 0.0
        if not (zt - z >= thr - 1e-6):
            return False, 0.0
        if aa > pk:
            pk = aa
    if not dock:  # the cruise into the contact
        for j in range(s2.shape[0]):
            if not (interp(tk - lead + s2[j], t, zb, zb[0], zb[zb.shape[0] - 1]) - (z1 + v * s2[j]) >= -1e-6):
                return False, 0.0
    return True, pk


@njit(inline="always")
def _fill(t_s, z0, v0, a0, t, zb, vb, fr, dock, lead, ease_a, lin, s2, zg, vg, t_min, t_max, a_plan, z_min, z_max,
          strike_t, g, first, k, ok, v1, peak, done):
    """`meet` into buffers k (≥ K), ok, v1, peak (F, ≥ K), done (F,) -> K (their first K columns written)."""
    i0 = np.searchsorted(t, t_s + t_min + lead - 1e-9)  # t increases: the window [lo, hi] is a run of it
    i1 = np.searchsorted(t, t_s + t_max + lead + 1e-9, side="right")
    K = 0
    for i in range(i0, i1):
        if vb[i] <= 0:
            k[K] = i
            K += 1
    F = ok.shape[0]
    ok[:, :K] = False
    v1[:, :K] = np.nan
    peak[:, :K] = np.nan
    da = (-g if dock else 0.0) - a0
    done[:] = False
    left = F
    for i in range(K):
        if left == 0:
            break
        zk, vk, tk = zb[k[i]], vb[k[i]], t[k[i]]
        T = tk - lead - t_s
        T3, T4, T5 = math.pow(T, 3.0), math.pow(T, 4.0), math.pow(T, 5.0)
        capk = 0.0 if dock else interp(zk, zg, vg, 0.0, 0.0)
        shared = not dock and capk == 0.0  # out of V(z)'s range: every speed's candidate is this one (v ±0)
        have, good, pk = False, False, 0.0
        for f in range(F):
            if done[f]:
                continue
            v = vk if dock else (-fr[f]) * capk
            v1[f, i] = v
            if not (shared and have):
                good, pk = _ok(t_s, z0, v0, a0, T, T3, T4, T5, da, zk, vk, tk, v, t, zb, vb, dock, lead, ease_a, lin,
                               s2, zg, vg, a_plan, z_min, z_max, strike_t)
                have = True
            if good:
                ok[f, i] = True
                peak[f, i] = pk
                if first:
                    done[f] = True
                    left -= 1
    return K


@njit()
def meet(t_s, z0, v0, a0, t, zb, vb, fr, dock, lead, ease_a, lin, s2, zg, vg,
         t_min, t_max, a_plan, z_min, z_max, strike_t, g, first=False):
    """-> (k (K,) candidate indices, ok (F, K), end v (F, K), peak |acc| (F, K), NaN where not ok).
    dock: F = 1, ends at the ball's v and −g; else ends at −fr·V(z) and acc 0 after a cruise of `lead`.
    ease_a: the dock's ease to rest (NaN: none). first: each row only up to its first ok candidate (the
    later ones read False and their end v NaN: try_touch takes each speed's earliest contact)."""
    F, n = (1 if dock else fr.shape[0]), t.shape[0]
    k, ok, v1, peak = np.empty(n, np.int64), np.empty((F, n), np.bool_), np.empty((F, n)), np.empty((F, n))
    K = _fill(t_s, z0, v0, a0, t, zb, vb, fr, dock, lead, ease_a, lin, s2, zg, vg, t_min, t_max, a_plan, z_min, z_max,
              strike_t, g, first, k, ok, v1, peak, np.empty(F, np.bool_))
    return k[:K].copy(), ok[:, :K].copy(), v1[:, :K].copy(), peak[:, :K].copy()


@njit()
def scan(ts, zs, vs, accs, j0, t, zb, vb, fr, dock, lead, ease_a, lin, s2, zg, vg, t_min, t_max, a_plan, z_min, z_max,
         strike_t, g, first):
    """The first start j ≥ j0 (times ts, states zs, vs, accs) with an ok candidate -> (j, meet's k, ok, end v, peak);
    j −1: none. Each start's check is `meet`'s (the planners' loops over starts, without a Python call per start),
    into one set of buffers."""
    F, n = (1 if dock else fr.shape[0]), t.shape[0]
    k, ok, v1, peak = np.empty(n, np.int64), np.empty((F, n), np.bool_), np.empty((F, n)), np.empty((F, n))
    done = np.empty(F, np.bool_)
    for j in range(j0, ts.shape[0]):
        K = _fill(ts[j], zs[j], vs[j], accs[j], t, zb, vb, fr, dock, lead, ease_a, lin, s2, zg, vg, t_min, t_max,
                  a_plan, z_min, z_max, strike_t, g, first, k, ok, v1, peak, done)
        if ok[:, :K].any():
            return j, k[:K].copy(), ok[:, :K].copy(), v1[:, :K].copy(), peak[:, :K].copy()
    return -1, np.empty(0, np.int64), np.zeros((F, 0), np.bool_), np.empty((F, 0)), np.empty((F, 0))
