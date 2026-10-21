"""The oracle: the best a controller could do on a level, knowing F(t) in advance, with no latency or noise.

Per level one linear program (HiGHS) on a grid of DT: maximize the margin m = the ball's closest approach to the
plate's rim, min_t (R − |x(t)|), over the plate's motion, subject to the physics and the machine's authority.
In the plate frame a ball rolling without slip (I = k·m·r²) on a plate tilted by the normal n (|n| = sin θ) and
translating with acceleration a_p obeys (m(1+k)·ẍ = −m·g_eff·n − m·a_p + F, the friction f = −k·m·ẍ):
    ẍ = (−g_eff·n − a_p)/(1 + k) + a_d,    g_eff = g − F_z/m,    a_d = F_h/(m(1+k))   (rl/disturb.py's units)
- tilt: n integrates its rate w, |w| ≤ W per axis, |Δw| ≤ Ẇ·DT, |n| ≤ sin(cap) (a 16-gon around the disc);
- translation: p, ṗ, a_p, |p| ≤ P, |ṗ| ≤ V, |a_p| ≤ A per axis (the region's box and the drives' limits);
- no slip: |ẍ| ≤ μ·g_eff/k (a 16-gon around it); g_eff ≤ 0 or an upward kick is a hop (2Δv_z/g): the plate has no
  hold on the ball then (its horizontal motion is a_d·(1+k) alone);
- the rim: a 32-gon inside the disc |x| ≤ R − m (m conservative by R·(1 − cos π/32) ≤ 0.7 mm at most).
The polygons around the authority sets and the per-axis boxes make it optimistic (an upper bound on what the
machine can do); the plate's own heave (z authority) is left out: a stated deviation (docs/rl.md).
m < 0: infeasible (no plate motion keeps the ball on). Units: mm, s; n unitless.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
from scipy.optimize import linprog
from scipy.sparse import coo_matrix

G = 9806.65  # mm/s²
DT = 0.02  # s: the oracle's grid (the levels are averaged onto it from rl/disturb.py `series`)
K_DISC, K_SET = 32, 16


@dataclass(frozen=True)
class Authority:
    cap: float  # deg: the tilt the region allows about home
    W: float  # 1/s: |ṅ| per axis
    Wdot: float  # 1/s²
    P: float  # mm: translation per axis
    V: float  # mm/s
    A: float  # mm/s²


@dataclass(frozen=True)
class Ball:
    k: float = 0.4
    mu: float = 0.4
    R: float = 140.0  # mm: the plate's radius (where the ball leaves it)


def grid(acc: np.ndarray, kick: np.ndarray, rate: float, dt: float = DT):
    """(steps, 3) forcing and kicks of one level from its canonical series (rate Hz) onto the oracle's grid."""
    per = int(round(dt * rate))
    T = acc.shape[0] // per
    return acc[: T * per].reshape(T, per, 3).mean(1), kick[: T * per].reshape(T, per, 3).sum(1)


def solve(acc: np.ndarray, kick: np.ndarray, x0, v0, au: Authority, ball: Ball, dt: float = DT):
    """Margin m (mm) and the plan for one level on the oracle grid: acc (T, 3) mm/s², kick (T, 3) mm/s."""
    T = len(acc)
    geff = G - acc[:, 2]
    hop = geff <= 0
    up = np.flatnonzero(kick[:, 2] > 0)
    for t in up:  # an upward kick: in the air for 2·Δv_z/g
        hop[t: t + int(np.ceil(2 * kick[t, 2] / G / dt)) + 1] = True
    c = (~hop).astype(float)  # the plate's hold on the ball
    ad = np.where(hop[:, None], acc[:, :2] * (1 + ball.k), acc[:, :2])
    # variables: per axis j: x, v, n, p, q (T+1 each), w, a (T each); then m
    nS, nU = T + 1, T
    off = {}
    pos = 0
    for name, ln in (("x", nS), ("v", nS), ("n", nS), ("p", nS), ("q", nS), ("w", nU), ("a", nU)):
        off[name] = pos
        pos += 2 * ln
    im = pos
    nv = pos + 1

    def ix(name, t, j):
        ln = nU if name in ("w", "a") else nS
        return off[name] + j * ln + t

    rows, cols, vals, beq, r = [], [], [], [], 0

    def eq(terms, rhs):
        nonlocal r
        for col, v in terms:
            rows.append(r)
            cols.append(col)
            vals.append(v)
        beq.append(rhs)
        r += 1

    h = dt * dt / 2
    for j in range(2):
        for t in range(T):
            g1 = c[t] * geff[t] / (1 + ball.k)
            a1 = c[t] / (1 + ball.k)
            # u = −g1·(n_t + dt/2·w_t) − a1·a_t + ad_t
            u = [(ix("n", t, j), -g1), (ix("w", t, j), -g1 * dt / 2), (ix("a", t, j), -a1)]
            eq([(ix("v", t + 1, j), 1), (ix("v", t, j), -1)] + [(cc, -dt * v) for cc, v in u], dt * ad[t, j] + kick[t, j])
            eq([(ix("x", t + 1, j), 1), (ix("x", t, j), -1), (ix("v", t, j), -dt)] + [(cc, -h * v) for cc, v in u],
               h * ad[t, j] + dt * kick[t, j])  # a kick lands at the step's start
            eq([(ix("n", t + 1, j), 1), (ix("n", t, j), -1), (ix("w", t, j), -dt)], 0.0)
            eq([(ix("p", t + 1, j), 1), (ix("p", t, j), -1), (ix("q", t, j), -dt), (ix("a", t, j), -h)], 0.0)
            eq([(ix("q", t + 1, j), 1), (ix("q", t, j), -1), (ix("a", t, j), -dt)], 0.0)
    A_eq = coo_matrix((vals, (rows, cols)), shape=(r, nv)).tocsr()
    # inequalities
    rows, cols, vals, bub, r = [], [], [], [], 0

    def le(terms, rhs):
        nonlocal r
        for col, v in terms:
            rows.append(r)
            cols.append(col)
            vals.append(v)
        bub.append(rhs)
        r += 1

    cd = np.cos(np.pi / K_DISC)
    th = 2 * np.pi * np.arange(K_DISC) / K_DISC
    for t in range(1, T + 1):
        for a in th:
            le([(ix("x", t, 0), np.cos(a)), (ix("x", t, 1), np.sin(a)), (im, cd)], ball.R * cd)
    ts = 2 * np.pi * np.arange(K_SET) / K_SET
    scap = np.sin(np.radians(au.cap))
    for t in range(1, T + 1):
        for a in ts:
            le([(ix("n", t, 0), np.cos(a)), (ix("n", t, 1), np.sin(a))], scap)
    for j in range(2):
        for t in range(T):
            dw = [(ix("w", t, j), 1)] + ([(ix("w", t - 1, j), -1)] if t else [])
            le(dw, au.Wdot * dt)
            le([(cc, -v) for cc, v in dw], au.Wdot * dt)
    for t in range(T):  # no slip while held
        if hop[t]:
            continue
        g1, a1 = geff[t] / (1 + ball.k), 1 / (1 + ball.k)
        lim = ball.mu * geff[t] / ball.k
        for a in ts:
            terms, rhs = [], lim
            for j, cs in ((0, np.cos(a)), (1, np.sin(a))):
                terms += [(ix("n", t, j), -g1 * cs), (ix("w", t, j), -g1 * dt / 2 * cs), (ix("a", t, j), -a1 * cs)]
                rhs -= ad[t, j] * cs
            le(terms, rhs)
    A_ub = coo_matrix((vals, (rows, cols)), shape=(r, nv)).tocsr()
    lo, hi = np.full(nv, -np.inf), np.full(nv, np.inf)
    for j in range(2):
        for name, bound in (("p", au.P), ("q", au.V), ("w", au.W), ("a", au.A)):
            ln = nU if name in ("w", "a") else nS
            lo[off[name] + j * ln: off[name] + (j + 1) * ln] = -bound
            hi[off[name] + j * ln: off[name] + (j + 1) * ln] = bound
        for name, val in (("x", x0[j]), ("v", v0[j]), ("n", 0.0), ("p", 0.0), ("q", 0.0)):
            lo[ix(name, 0, j)] = hi[ix(name, 0, j)] = val
    lo[im], hi[im] = -np.inf, ball.R - float(np.hypot(*x0))
    cost = np.zeros(nv)
    cost[im] = -1.0
    res = linprog(cost, A_ub=A_ub, b_ub=bub, A_eq=A_eq, b_eq=beq, bounds=np.c_[lo, hi], method="highs")
    if res.status != 0:
        return {"m": float("nan"), "status": res.message}
    z = res.x

    def get(name, ln):
        return np.stack([z[off[name] + j * ln: off[name] + (j + 1) * ln] for j in range(2)], 1)

    return {"m": float(z[im]), "x": get("x", nS), "n": get("n", nS), "p": get("p", nS), "a": get("a", nU), "hop": hop}
