"""How far each leg is from leaving its IK (space/ik.py solve_leg): the three
conditions a leg's solve needs, as residuals that are ≥ 0 where it solves
and smooth in the pose (necessary for a solve, not sufficient: the closure
tolerances near a gimbal lock and the walk's step limits are not bounded) —
the crank's reach (h² − k²)/2h (mm: the upper joint's
circle meets the crank's; h − |k| to first order where it is 0, without
the kink of |k| where k changes sign, which no series bounds), then the discriminants of the lower pair (Rc, R1)
and of the gimbal (Rr, R2) subproblems (dimensionless, + the solver's
tolerance). space/error.py bounds their fall over the error ball as any
other quantity's (space/nbfall.py): a leg whose residual can reach 0
inside the ball is out of reach within the error, though every one of
the ball's states solves.
"""

from __future__ import annotations

import math
from typing import TYPE_CHECKING

import numpy as np

from source.jitcache import fresh

from . import ik, ikpose
from core.tol import G2_TOL
from .ik import _add, _dot, _mtm, _mtv, _mv, g2_form, rot_into, _sc, _sub, _wrap, forward, njit

if TYPE_CHECKING:
    from .tracked_platform import Platform

fresh(__file__)  # cached kernels keyed to every source they inline (source/jitcache.py)


@njit()
def _g2(w1, w2, p, q):
    return g2_form(w1, w2, p, q)[2] + G2_TOL


@njit()
def leg(P, W, lower, upper, d0, rod, pivot, c, e1, e2, Rt, tt, prev, branch, out, S, G, R, t):
    """One leg's three residuals at mount target (Rt, tt) on crank branch
    ±1 -> out 3 (filled; −inf after the first that fails)."""
    out[0], out[1], out[2] = -math.inf, -math.inf, -math.inf
    ut = _add(_mv(Rt, upper), tt)
    u = _sub(ut, pivot)
    a, b = _dot(u, e1), _dot(u, e2)
    h = math.hypot(a, b)
    k = (_dot(u, u) + c * c - rod * rod) / (2 * c)
    out[0] = (h * h - k * k) / (2 * h) if h > 0 else -math.inf  # h − |k| where it is 0, smooth where k changes sign
    if not out[0] >= 0:
        return
    d = math.acos(k / h)
    th = _wrap(math.atan2(b, a) + d) if branch > 0 else _wrap(math.atan2(b, a) - d)
    rot_into(W[0], th, S)
    lw = _add(_mv(S, lower), _sub(P[0], _mv(S, P[0])))
    aim = _sub(ut, lw)
    aim = _mtv(S, _sc(1 / math.sqrt(_dot(aim, aim)), aim))
    out[1] = _g2(W[1], W[2], d0, aim)
    if not out[1] >= 0:
        return
    l0, l1, _, _ = ik._pk2_nearest(W[1], W[2], d0, aim, prev[1], prev[2])
    q = np.zeros(6)
    q[0], q[1], q[2] = th, l0, l1
    forward(P, W, q, R, t)
    _mtm(R[2], Rt, G)
    out[2] = _g2(W[3], W[4], W[5], _mv(G, W[5]))


@njit()
def legs(P, W, lower, upper, d0, rod, pivot, c, e1, e2, Rt, tt, prev, branch, out):
    """Rt B×6×3×3, tt B×6×3, prev 6×6, branch 6 -> out B×6×3 (filled)."""
    S, G, R, t = np.empty((3, 3)), np.empty((3, 3)), np.empty((6, 3, 3)), np.empty((6, 3))
    for n in range(Rt.shape[0]):
        for i in range(6):
            leg(
                P[i],
                W[i],
                lower[i],
                upper[i],
                d0[i],
                rod[i],
                pivot[i],
                c[i],
                e1[i],
                e2[i],
                Rt[n, i],
                tt[n, i],
                prev[i],
                branch[i],
                out[n, i],
                S,
                G,
                R,
                t,
            )


def residuals(P: Platform, poses) -> np.ndarray:
    """Platform P's legs at poses (B×6) from its current joints, on its
    branches -> B×6×3 (crank reach mm, lower pair, gimbal)."""
    flat = np.ascontiguousarray(np.asarray(poses, float).reshape(-1, 6))
    B, L = len(flat), P.legs
    Rp, tp, Rt, tt = np.empty((B, 3, 3)), np.empty((B, 3)), np.empty((B, 6, 3, 3)), np.empty((B, 6, 3))
    ikpose.targets(flat, P.center, *P.mounts, Rp, tp, Rt, tt)
    out = np.empty((B, 6, 3))
    legs(
        L.P,
        L.W,
        L.lower,
        L.upper,
        L.d0,
        L.rod,
        L.pivot,
        L.c,
        L.e1,
        L.e2,
        Rt,
        tt,
        np.ascontiguousarray(P.qs, float),
        np.asarray(P.branches, np.int64),
        out,
    )
    return out
