"""Batched ball flights compiled (catching/flight.py's law: gravity, quadratic drag, Magnus; RK4), for the
planner's ~10 ms budget: numpy's RK4 costs ~50 µs a step whatever the batch, this ~0.05 µs a ball-step.

    track(p, v, w, cd, cl, dt, n) -> (n+1, 6) one ball's [p, v] every dt (m, m/s)
    at(p, v, w, cd, cl, dt, tf)   -> (N, 6) each ball's [p, v] at its own time tf (N,) (RK4 to the last
                                      whole step, then one step of the rest)
cd: catching/flight.py drag_c (1/m); cl: ½ρ·π·r³/m (Magnus: a += cl·(w × v)). Not bit-identical to
catching/flight.fly (its operations' order is numpy's): the same law, within 1e-9 m over a second.
"""

from __future__ import annotations

import math

import numpy as np

from balance.ball import Ball
from catching.flight import drag_c, lift_c
from source.jitcache import fresh
from space.nbjit import njit

fresh(__file__)
G = 9.81


def coeffs(ball: Ball) -> tuple[float, float]:
    return drag_c(ball), lift_c(ball)


@njit(inline="always")
def _acc(vx, vy, vz, wx, wy, wz, cd, cl):
    s = math.sqrt(vx * vx + vy * vy + vz * vz)
    return (-cd * s * vx + cl * (wy * vz - wz * vy), -cd * s * vy + cl * (wz * vx - wx * vz),
            -G - cd * s * vz + cl * (wx * vy - wy * vx))


@njit(inline="always")
def _rk4(x, w, cd, cl, h):
    """One RK4 step of state x (6,) in place."""
    px, py, pz, vx, vy, vz = x[0], x[1], x[2], x[3], x[4], x[5]
    a1 = _acc(vx, vy, vz, w[0], w[1], w[2], cd, cl)
    a2 = _acc(vx + h / 2 * a1[0], vy + h / 2 * a1[1], vz + h / 2 * a1[2], w[0], w[1], w[2], cd, cl)
    v2 = (vx + h / 2 * a1[0], vy + h / 2 * a1[1], vz + h / 2 * a1[2])
    a3 = _acc(vx + h / 2 * a2[0], vy + h / 2 * a2[1], vz + h / 2 * a2[2], w[0], w[1], w[2], cd, cl)
    v3 = (vx + h / 2 * a2[0], vy + h / 2 * a2[1], vz + h / 2 * a2[2])
    a4 = _acc(vx + h * a3[0], vy + h * a3[1], vz + h * a3[2], w[0], w[1], w[2], cd, cl)
    v4 = (vx + h * a3[0], vy + h * a3[1], vz + h * a3[2])
    x[0] = px + h / 6 * (vx + 2 * v2[0] + 2 * v3[0] + v4[0])
    x[1] = py + h / 6 * (vy + 2 * v2[1] + 2 * v3[1] + v4[1])
    x[2] = pz + h / 6 * (vz + 2 * v2[2] + 2 * v3[2] + v4[2])
    x[3] = vx + h / 6 * (a1[0] + 2 * a2[0] + 2 * a3[0] + a4[0])
    x[4] = vy + h / 6 * (a1[1] + 2 * a2[1] + 2 * a3[1] + a4[1])
    x[5] = vz + h / 6 * (a1[2] + 2 * a2[2] + 2 * a3[2] + a4[2])


@njit()
def track(p, v, w, cd, cl, dt, n):
    out = np.empty((n + 1, 6))
    x = np.empty(6)
    x[:3], x[3:] = p, v
    out[0] = x
    for i in range(n):
        _rk4(x, w, cd, cl, dt)
        out[i + 1] = x
    return out


@njit()
def at(p, v, w, cd, cl, dt, tf):
    N = p.shape[0]
    out = np.empty((N, 6))
    x = np.empty(6)
    for j in range(N):
        x[:3], x[3:] = p[j], v[j]
        k = int(math.floor(tf[j] / dt))
        for _ in range(k):
            _rk4(x, w[j], cd, cl, dt)
        r = tf[j] - k * dt
        if r > 0:
            _rk4(x, w[j], cd, cl, r)
        out[j] = x
    return out


def launch(C, T, tf, ball: Ball, w=None, dt: float = 2e-3, iters: int = 10, tol: float = 2e-5):
    """host/launch.py's "time" mode for N launches at once: the velocities that put balls leaving C (N, 3) m at T (3,)
    after tf (N,) s, drag and lift (w: spin, rad/s) in; Broyden per ball. -> (v (N, 3), miss (N,) m)."""
    C = np.ascontiguousarray(np.atleast_2d(C), float)
    N = len(C)
    tf = np.ascontiguousarray(np.broadcast_to(np.asarray(tf, float), (N,)))
    w = np.zeros((N, 3)) if w is None else np.ascontiguousarray(np.broadcast_to(np.asarray(w, float), (N, 3)))
    T = np.asarray(T, float)
    cd, cl = coeffs(ball)
    v = (T - C) / tf[:, None] + np.array([0.0, 0.0, G]) * tf[:, None] / 2
    J = tf[:, None, None] * np.eye(3)  # dp(tf)/dv: tf·I without drag; Broyden's update per ball after each step
    miss, r0, v0 = np.full(N, np.inf), None, None
    for _ in range(iters):
        r = at(C, v, w, cd, cl, dt, tf)[:, :3] - T
        miss = np.sqrt((r * r).sum(1))
        if miss.max() < tol:
            break
        if r0 is not None:
            assert v0 is not None  # (set with r0)
            dv, dr = v - v0, r - r0
            den = (dv * dv).sum(1)
            upd = den > 1e-18
            J[upd] += (dr[upd] - (J[upd] @ dv[upd][..., None])[..., 0])[..., None] * dv[upd][:, None, :] / den[upd][:, None, None]
        r0, v0 = r, v
        v = v - np.linalg.solve(J, r[..., None])[..., 0]
    return v, miss
