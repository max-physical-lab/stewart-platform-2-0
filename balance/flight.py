"""A ball in flight: gravity, quadratic drag, Magnus lift; batched.

State per throw: position p (m), velocity v (m/s), world Z up. Forces per
unit mass (balance/ball.py's drag, so the plant and the planner agree):
    a = g + (−c_d·|v|·v) + c_l·(ŝ × v)·|v|,   c_d = ½ρ·Cd·A/m,
with the lift coefficient C_L = S = r|ω|/|v| (spin ratio; ASSUMED: neither
ball's C_L is measured at these Reynolds numbers, docs/catching.md) folded
into c_l = ½ρ·A·C_L/m. Spin decay over a ≤ 1 s flight is ignored.

Everything is vectorised over a leading batch axis: N throws are one RK4 loop,
no per-throw Python (the RL path, docs/catching.md §RL).
"""

from __future__ import annotations

import math

import numpy as np

from balance.ball import AIR, Ball

G = 9.81
GRAV = np.array([0.0, 0.0, -G])


def drag_c(ball: Ball) -> float:
    """c_d (1/m): drag acceleration = c_d·|v|²."""
    return 0.5 * AIR * ball.cd * math.pi * ball.radius ** 2 / ball.mass


def lift_c(ball: Ball) -> float:
    """c_l (1/m): Magnus acceleration = c_l·(ω × v), ½ρ·π·r³/m (C_L = r|ω|/|v| folded in)."""
    return 0.5 * AIR * math.pi * ball.radius ** 3 / ball.mass


def accel(v: np.ndarray, ball: Ball, spin: np.ndarray | None = None) -> np.ndarray:
    """(N, 3) acceleration of balls moving at v (N, 3); spin (N, 3) rad/s or None."""
    speed = np.linalg.norm(v, axis=-1, keepdims=True)
    a = GRAV - drag_c(ball) * speed * v
    if spin is not None:
        # F = ½ρA·C_L·|v|²·(ω̂×v̂), C_L = r|ω|/|v|  ->  ½ρA·r/m · (ω × v)
        a = a + lift_c(ball) * np.cross(spin, v)
    return a


def fly(p0, v0, ball: Ball, dt: float = 1e-3, t_max: float = 3.0, z_stop: float | None = None,
        spin=None) -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """RK4 from (p0, v0), each (N, 3) (or (3,)): (t (T,), p (T, N, 3), v (T, N, 3)).

    Stops at t_max, or once every throw is below z_stop while descending
    (rows after a throw's own crossing keep integrating: callers interpolate)."""
    p = np.atleast_2d(np.asarray(p0, float)).copy()
    v = np.atleast_2d(np.asarray(v0, float)).copy()
    s = None if spin is None else np.broadcast_to(np.asarray(spin, float), p.shape)
    ts, ps, vs = [0.0], [p.copy()], [v.copy()]
    t = 0.0
    while t < t_max - 1e-12:
        k1v, k1p = accel(v, ball, s), v
        k2v, k2p = accel(v + dt / 2 * k1v, ball, s), v + dt / 2 * k1v
        k3v, k3p = accel(v + dt / 2 * k2v, ball, s), v + dt / 2 * k2v
        k4v, k4p = accel(v + dt * k3v, ball, s), v + dt * k3v
        p = p + dt / 6 * (k1p + 2 * k2p + 2 * k3p + k4p)
        v = v + dt / 6 * (k1v + 2 * k2v + 2 * k3v + k4v)
        t += dt
        ts.append(t)
        ps.append(p.copy())
        vs.append(v.copy())
        if z_stop is not None and np.all((p[:, 2] < z_stop) & (v[:, 2] < 0)):
            break
    return np.array(ts), np.array(ps), np.array(vs)


def crossing(t: np.ndarray, p: np.ndarray, v: np.ndarray, z: float) -> dict:
    """Where each throw first comes down through height z (linear between
    RK4 rows; dt = 1 ms: < 0.01 mm). Arrays (N,) / (N, 3); NaN if it never does."""
    below = (p[:, :, 2] < z) & (v[:, :, 2] < 0)
    below[1:] &= p[:-1, :, 2] >= z  # a real crossing: the row before is at or above z
    below[0] = False
    n = p.shape[1]
    k = np.where(below.any(0), below.argmax(0), -1)
    out = {"t": np.full(n, np.nan), "p": np.full((n, 3), np.nan), "v": np.full((n, 3), np.nan)}
    ok = k > 0
    i, j = k[ok], np.where(ok)[0]
    w = (p[i - 1, j, 2] - z) / (p[i - 1, j, 2] - p[i, j, 2])
    out["t"][ok] = t[i - 1] + w * (t[i] - t[i - 1])
    out["p"][ok] = p[i - 1, j] + w[:, None] * (p[i, j] - p[i - 1, j])
    out["v"][ok] = v[i - 1, j] + w[:, None] * (v[i, j] - v[i - 1, j])
    return out


def aim(origin, target, elevation_deg, ball: Ball, iters: int = 40) -> np.ndarray:
    """Launch speeds (N,) that bring throws from origin (N, 3) at elevation
    (N,) deg, heading at target (N, 3), down through the targets' common
    height at the target (bisection on speed; drag makes it non-closed-form).
    NaN: out of reach below 15 m/s. No spin (its sideways drift is not aimed out)."""
    origin, target = np.atleast_2d(origin).astype(float), np.atleast_2d(target).astype(float)
    if np.ptp(target[:, 2]) > 0:
        raise ValueError("aim: the targets must share one height")
    el = np.radians(np.broadcast_to(np.asarray(elevation_deg, float), origin.shape[:1]))
    flat = target[:, :2] - origin[:, :2]
    head = flat / np.maximum(np.linalg.norm(flat, axis=1, keepdims=True), 1e-12)
    rng = np.linalg.norm(flat, axis=1)
    lo, hi = np.full(len(el), 0.05), np.full(len(el), 15.0)

    def reach(speed):
        v0 = np.column_stack([head * (speed * np.cos(el))[:, None], speed * np.sin(el)])
        z = target[0, 2]
        t, p, v = fly(origin, v0, ball, dt=2e-3, t_max=15.0, z_stop=z - 0.01)
        hit = crossing(t, p, v, z)["p"]
        return np.nan_to_num(np.einsum("ij,ij->i", hit[:, :2] - origin[:, :2], head), nan=-1.0)  # never there: short

    far = reach(hi) >= rng
    for _ in range(iters):
        mid = (lo + hi) / 2
        short = reach(mid) < rng
        lo, hi = np.where(short, mid, lo), np.where(short, hi, mid)
    return np.where(far, (lo + hi) / 2, np.nan)


def terminal(ball: Ball) -> float:
    """m/s: the ball's terminal speed in free fall (gravity against quadratic drag)."""
    return math.sqrt(G / drag_c(ball))
