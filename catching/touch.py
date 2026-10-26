"""The plant's touch law, in the planner's hands (docs/catching-frontier.md §4, "aim law"): `strike` and `bounce_normal`.

catching/steer.py's original aim reads one touch as frictionless and small-angle: the ball leaves with v_l + (1+e)·v_rel·n. The plant's touch
(balance/impact.py) is Routh–Coulomb: the normal impulse (1+e)·|v_n| along the plate's normal N, then a tangential impulse
P = −(1+e_x)·k/(1+k)·s (s the contact point's velocity along the plate, μ·J_n at most) on the ball's contact point, which also spins it.
Seen from the rolling speed U = (v + k·w)/(1+k) (w the contact point's lead over v: no spin, w = 0, U = v/(1+k)) friction leaves U alone on a level
plate and takes the rest of v to U − e_x·(v − U): a golf ball's sideways speed is 69 % after a level touch, ping-pong's 60 % (e_x 0), and the tilt
pushes it by v_rel·((1+e) − (1+e_x)·k/(1+k))·n, 17 % (golf) / 21 % (ping-pong) less than (1+e)·v_rel·n. The old law planned for v_out = v_l
+ (1+e)·v_rel·n, so a ball arriving at 500 mm/s was sent 150 mm/s (3 at 4 m/s: 2° of tilt) the wrong way.

`strike(v, U, n, v_rel, u, ball)` is the touch: the ball's sideways velocity v (2), its rolling speed U (2; the spin follows, only about horizontal axes),
the plate's normal's horizontal part n (2), closing at v_rel on a plate rising at u -> (v_out, U_out). `bounce_normal` inverts it for the n that sends the
ball off at v_des (a fixed point on the small-angle gain: the map is almost linear in n; μ·J_n caps it for a slipping touch). The nominal ball (e, k, μ, e_x):
the draw's μ ±50 % and e ±0.05 are the world's.
"""

from __future__ import annotations

import math

import numpy as np

Z = np.array([0.0, 0.0, 1.0])
N_MAX = 0.9  # |n| the inversion does not search past
TOL = 2.0  # mm/s: the inversion's stop
ITERS = 8


def strike(v, U, n, v_rel: float, u: float, ball) -> tuple[np.ndarray, np.ndarray]:
    """(v_out, U_out) (2 each, mm/s) of one touch (module doc); the touch law of balance/impact.py (strike), the normal impulse (1+e)·|v_n|."""
    e, k, mu, ex = ball.restitution, ball.k, ball.mu, ball.ex
    v, U, n = (np.asarray(x, float) for x in (v, U, n))
    N = np.array([n[0], n[1], math.sqrt(max(1.0 - float(n @ n), 1e-12))])
    vb = np.array([v[0], v[1], u - v_rel])
    w = ((1.0 + k) * U - v) / k
    om = np.cross(Z, [w[0], w[1], 0.0])  # (ω·r: the contact point's velocity on a level plate is v − w)
    c = vb + np.cross(om, -N) - u * Z  # the contact point's velocity relative to the plate (rising at u)
    vn = float(c @ N)
    if vn >= 0.0:
        return v.copy(), U.copy()
    P = -(1.0 + ex) * k / (1.0 + k) * (c - vn * N)
    cap, mag = mu * (1.0 + e) * -vn, float(np.linalg.norm(P))
    if mag > cap:
        P *= cap / mag
    out = vb + (1.0 + e) * -vn * N + P
    w_o = np.cross(om - np.cross(N, P) / k, Z)[:2]  # (Δ(ω·r) = −N × P / k)
    return out[:2], (out[:2] + k * w_o) / (1.0 + k)


def bounce_normal(target, v, U, v_rel: float, u: float, ball) -> np.ndarray:
    """n (2): the plate normal's horizontal part that sends the ball off at `target` (mm/s) after this touch (module doc); the best it found if the
    iteration does not close (|n| ≤ N_MAX)."""
    e, k, ex = ball.restitution, ball.k, ball.ex
    gain = v_rel * ((1.0 + e) - (1.0 + ex) * k / (1.0 + k))
    target = np.asarray(target, float)
    n = np.zeros(2)
    for _ in range(ITERS):
        err = target - strike(v, U, n, v_rel, u, ball)[0]
        if float(np.linalg.norm(err)) < TOL:
            break
        n = n + err / gain
        m = float(np.linalg.norm(n))
        if m > N_MAX:
            n *= N_MAX / m
    return n
