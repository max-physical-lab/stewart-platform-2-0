"""Ball flights with the wall's bounce, compiled (the wall rally's planner and screen; SI: m, m/s, rad/s).

returning/nbfly.py's flight (gravity, quadratic drag, Magnus; RK4) with the wall of balance/wall.py: a step that
crosses the face (the ball's center within r of it, closing) is cut at the crossing (linear in the gap), the event
map applied there (balance/wall.py's: e_w on the normal, Routh–Coulomb with e_x capped at μ_w·J_n, the spin with
it), the rest of the step flown after. The plant applies the same map up to one plant step early (≤ 1 mm).

    W = wall_params(wall, center_mm, ball): [n_x, n_y, d, e_w, μ_w, e_x, k, r]  (balance/wall.py Wall.face; k, r the ball's)
    track(p, v, w, cd, cl, dt, n, W) -> (n+1, 9) one ball's [p, v, ω] every dt
    at(p, v, w, cd, cl, dt, tf, W)   -> (N, 9) each ball's [p, v, ω] at its own tf (N,)
    launch(C, T, tf, ball, W, w)     -> (v (N, 3), miss (N,)): the v that puts balls from C at T after tf, the
                                        wall on the way (Broyden per ball, as returning/nbfly.py launch)
"""

from __future__ import annotations

import math

import numpy as np

from balance.ball import Ball
from balance.wall import Wall
from returning.nbfly import _rk4, coeffs
from source.jitcache import fresh
from space.nbjit import njit

fresh(__file__)
G = 9.81
NX, NY, D, EW, MUW, EXW, K, R = range(8)


def wall_params(wall: Wall, center_mm, ball: Ball) -> np.ndarray:
    n0, n1, d = wall.face(center_mm)
    return np.array([n0, n1, d, wall.e, wall.mu, wall.ex, ball.k, ball.radius])


@njit(inline="always")
def _gap(x, W):
    return W[NX] * x[0] + W[NY] * x[1] - W[D] - W[R]


@njit()
def bounce(x, w, W):
    """balance/wall.py's event map on state x (6,) and spin w (3,), world, in place."""
    n0, n1, r, k = W[NX], W[NY], W[R], W[K]
    vn = n0 * x[3] + n1 * x[4]
    v0 = x[3] + r * (w[2] * n1)
    v1 = x[4] + r * (-w[2] * n0)
    v2 = x[5] + r * (w[1] * n0 - w[0] * n1)
    f = -(1.0 + W[EXW]) * k / (1.0 + k)
    P0, P1, P2 = f * (v0 - vn * n0), f * (v1 - vn * n1), f * v2
    jn = (1.0 + W[EW]) * -vn
    mag, cap = math.sqrt(P0 * P0 + P1 * P1 + P2 * P2), W[MUW] * jn
    if mag > cap:
        P0, P1, P2 = P0 * cap / mag, P1 * cap / mag, P2 * cap / mag
    x[3], x[4], x[5] = x[3] + jn * n0 + P0, x[4] + jn * n1 + P1, x[5] + P2
    kr = k * r
    w[0] += (-n1 * P2) / kr
    w[1] += (n0 * P2) / kr
    w[2] += (n1 * P0 - n0 * P1) / kr


@njit()
def _step(x, w, cd, cl, h, W, xs):
    """One RK4 step h of (x, w) in place, cut at the wall's face when it crosses it (xs: scratch (6,))."""
    g0 = _gap(x, W)
    xs[:] = x
    _rk4(x, w, cd, cl, h)
    g1 = _gap(x, W)
    if g0 >= 0.0 and g1 < 0.0 and W[NX] * x[3] + W[NY] * x[4] < 0.0:
        f = g0 / (g0 - g1)
        x[:] = xs
        _rk4(x, w, cd, cl, f * h)
        bounce(x, w, W)
        _rk4(x, w, cd, cl, (1.0 - f) * h)


@njit()
def track(p, v, w, cd, cl, dt, n, W):
    out = np.empty((n + 1, 9))
    x, ww, xs = np.empty(6), w.copy(), np.empty(6)
    x[:3], x[3:] = p, v
    out[0, :6], out[0, 6:] = x, ww
    for i in range(n):
        _step(x, ww, cd, cl, dt, W, xs)
        out[i + 1, :6], out[i + 1, 6:] = x, ww
    return out


@njit()
def at(p, v, w, cd, cl, dt, tf, W):
    N = p.shape[0]
    out = np.empty((N, 9))
    x, ww, xs = np.empty(6), np.empty(3), np.empty(6)
    for j in range(N):
        x[:3], x[3:], ww[:] = p[j], v[j], w[j]
        k = int(math.floor(tf[j] / dt))
        for _ in range(k):
            _step(x, ww, cd, cl, dt, W, xs)
        r = tf[j] - k * dt
        if r > 0:
            _step(x, ww, cd, cl, r, W, xs)
        out[j, :6], out[j, 6:] = x, ww
    return out


def unfolded(C, T, tf, W) -> np.ndarray:
    """(…, 3) drag-free, frictionless v' from C to T (…, 3) m after tf (…) s off the wall: the normal's motion
    after the face scaled by e_w (unfolded), the rest a free fall. A start in front of the face, T too."""
    n = np.array([W[NX], W[NY], 0.0])
    a = W[D] + W[R] - (C * n).sum(-1)  # (< 0: the distance to the face along −n)
    b = W[D] + W[R] - (T * n).sum(-1)
    vn = (a + b / W[EW]) / tf  # along n (< 0: toward the wall)
    tf3 = np.asarray(tf, float)[..., None]
    lat = (T - C) / tf3 + np.array([0.0, 0.0, G]) * tf3 / 2
    lat = lat - (lat * n).sum(-1)[..., None] * n
    return lat + vn[..., None] * n


def launch(C, T, tf, ball: Ball, W, w=None, dt: float = 2e-3, iters: int = 12, tol: float = 2e-5):
    """returning/nbfly.py launch through the wall (start: `unfolded`). -> (v (N, 3) m/s, miss (N,) m)."""
    C = np.ascontiguousarray(np.atleast_2d(C), float)
    N = len(C)
    tf = np.ascontiguousarray(np.broadcast_to(np.asarray(tf, float), (N,)))
    w = np.zeros((N, 3)) if w is None else np.ascontiguousarray(np.broadcast_to(np.asarray(w, float), (N, 3)))
    T = np.asarray(T, float)
    cd, cl = coeffs(ball)
    v = unfolded(C, T, tf, W)
    n = np.array([W[NX], W[NY], 0.0])
    J = tf[:, None, None] * (np.eye(3) - (1 + W[EW]) * np.outer(n, n))  # the unfolded map's: normal × −e_w
    miss, r0, v0 = np.full(N, np.inf), None, None
    for _ in range(iters):
        r = at(C, v, w, cd, cl, dt, tf, W)[:, :3] - T
        miss = np.sqrt((r * r).sum(1))
        if miss.max() < tol:
            break
        if r0 is not None:
            assert v0 is not None
            dv, dr = v - v0, r - r0
            den = (dv * dv).sum(1)
            upd = den > 1e-18
            J[upd] += (dr[upd] - (J[upd] @ dv[upd][..., None])[..., 0])[..., None] * dv[upd][:, None, :] / den[upd][:, None, None]
        r0, v0 = r, v
        v = v - np.linalg.solve(J, r[..., None])[..., 0]
    return v, miss
