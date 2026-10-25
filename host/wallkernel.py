"""host/flightkernel.py's propagation with the ball's Magnus lift: the rally's filter (host/wallflight.py) knows the
spin its own strike sent out (through the wall's map), so its model carries a += c_l·(ω × v) (catching/flight.py
lift_c; c_l dimensionless) besides gravity and drag, and its white acceleration noise covers only what is left.

The rally's tennis ball off a strike spins at tens of rad/s: at 3–4 m/s that is ~0.1–0.2 m/s² across the flight,
as large as its drag; unmodeled, it had to be covered by the process noise (Flight's 200 mm/s^1.5), which made the
filter forget its frames within ~0.1 s and read the incoming velocity off a short window (docs/rally.md §4.7).

The same arithmetic as flightkernel's substep (RK4 with the acceleration written out; F·P·Fᵀ in closed form, F the
kinematic [[I, hI], [0, I]]: drag's and lift's Jacobians left out as there); the rally's surface is read per substep
(host/flight.py's Python path), the plate's contacts flightkernel's `contact`.
"""

from __future__ import annotations

import math

import numba

from source.jitcache import fresh

from .flightkernel import C, G, Q

fresh(__file__)


@numba.njit(inline="always")
def _acc(v0, v1, v2, c, g, w0, w1, w2, cl):
    k = c * math.sqrt((v0 * v0 + v1 * v1) + v2 * v2)
    return (cl * (w1 * v2 - w2 * v1) - k * v0, cl * (w2 * v0 - w0 * v2) - k * v1,
            cl * (w0 * v1 - w1 * v0) - g - k * v2)


@numba.njit(cache=True)
def substep(x, P, h, prm, w, cl, xo, Po):
    """flightkernel.substep with the lift of spin w (rad/s) × c_l."""
    c, g = prm[C], prm[G]
    w0, w1, w2 = w[0], w[1], w[2]
    v0, v1, v2 = x[3], x[4], x[5]
    a1 = _acc(v0, v1, v2, c, g, w0, w1, w2, cl)
    a2 = _acc(v0 + h / 2 * a1[0], v1 + h / 2 * a1[1], v2 + h / 2 * a1[2], c, g, w0, w1, w2, cl)
    a3 = _acc(v0 + h / 2 * a2[0], v1 + h / 2 * a2[1], v2 + h / 2 * a2[2], c, g, w0, w1, w2, cl)
    a4 = _acc(v0 + h * a3[0], v1 + h * a3[1], v2 + h * a3[2], c, g, w0, w1, w2, cl)
    hh6, h6 = h * h / 6, h / 6
    for i in range(3):
        xo[i] = (x[i] + h * x[3 + i]) + hh6 * ((a1[i] + a2[i]) + a3[i])
        xo[3 + i] = x[3 + i] + h6 * (((a1[i] + 2 * a2[i]) + 2 * a3[i]) + a4[i])
    q = prm[Q]
    qpp, qpv, qvv = q * (h * h * h) / 3, q * (h * h) / 2, q * h
    for i in range(3):
        for j in range(3):
            a = P[i, j] + h * P[3 + i, j]
            b = P[i, 3 + j] + h * P[3 + i, 3 + j]
            d = i == j
            v = a + h * b
            Po[i, j] = v + qpp if d else v
            Po[i, 3 + j] = b + qpv if d else b
            cv = P[3 + i, j] + h * P[3 + i, 3 + j]
            Po[3 + i, j] = cv + qpv if d else cv
            Po[3 + i, 3 + j] = P[3 + i, 3 + j] + qvv if d else P[3 + i, 3 + j]

