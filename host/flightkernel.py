"""host/flight.py's propagation in numba: RK4 under gravity and drag, the covariance, the contacts.

The filter propagates in 1 ms substeps from its last frame: in Python ~12 µs a substep, 0.4 ms a frame's
latency and up to ~3 ms across a gap (a ball out of view up to `lost`), on the host's tick thread
(catching/offtick.py measured it the last thing over the 1.25 ms tick). Here ~0.1 µs a substep.

The arithmetic is written out, scalar by scalar, and the Python path (a surface that is not a plan,
`substep` and `contact` called per substep) runs the same compiled functions, so both are one set of bits,
on every platform: no BLAS (the covariance step is F·P·Fᵀ in closed form, F = [[I, hI], [0, I]]: numpy's
6×6 product summed some entries fused and some not, by data, not reproducibly), squares as x·x (libm's
pow(x, 2) is not x·x rounded in ~0.1 % of x), the dot product (v₀v₀ + v₁v₁) + v₂v₂.

Scope of that last-bit change (7422897): every Flight, so Return too (host/returner.py, host/retlearn.py,
host/extfeed.py, returning/early.py) besides Catch; Return's paired A/B of it is its own (not run here).

A plan's surface (`PlanSurface.packed`): its segments ending at or after the propagation's start (they
alone are read: catching/traj.py Path.at's bisection over them is the same), Path.at's other branches
(before its first segment, cruising after its last) and Seg.at's Horner, as written there.
"""

from __future__ import annotations

import math

import numba
import numpy as np

from source.jitcache import fresh

fresh(__file__)

# prm: c (drag, 1/mm), q (accel PSD), r (mm), e, seat, e_sigma, bounce_v, bounce_z, SUB, G (mm/s²)
C, Q, R, E, SEAT, E_SIGMA, BOUNCE_V, BOUNCE_Z, SUB, G = range(10)


@numba.njit(inline="always")
def _acc(v0, v1, v2, c, g):
    k = c * math.sqrt((v0 * v0 + v1 * v1) + v2 * v2)
    return 0.0 - k * v0, 0.0 - k * v1, -g - k * v2


@numba.njit(cache=True)
def substep(x, P, h, prm, xo, Po):
    """(x, P) one RK4 substep h on (no contact), into (xo, Po) (not x, P: they are read throughout)."""
    c, g = prm[C], prm[G]
    v0, v1, v2 = x[3], x[4], x[5]
    a1 = _acc(v0, v1, v2, c, g)
    a2 = _acc(v0 + h / 2 * a1[0], v1 + h / 2 * a1[1], v2 + h / 2 * a1[2], c, g)
    a3 = _acc(v0 + h / 2 * a2[0], v1 + h / 2 * a2[1], v2 + h / 2 * a2[2], c, g)
    a4 = _acc(v0 + h * a3[0], v1 + h * a3[1], v2 + h * a3[2], c, g)
    hh6, h6 = h * h / 6, h / 6
    for i in range(3):
        xo[i] = (x[i] + h * x[3 + i]) + hh6 * ((a1[i] + a2[i]) + a3[i])
        xo[3 + i] = x[3 + i] + h6 * (((a1[i] + 2 * a2[i]) + 2 * a3[i]) + a4[i])
    q = prm[Q]
    qpp, qpv, qvv = q * (h * h * h) / 3, q * (h * h) / 2, q * h
    Pn = Po
    for i in range(3):
        for j in range(3):
            a = P[i, j] + h * P[3 + i, j]  # (A + hC): rows of F·P
            b = P[i, 3 + j] + h * P[3 + i, 3 + j]  # (B + hD)
            d = i == j
            v = a + h * b
            Pn[i, j] = v + qpp if d else v
            Pn[i, 3 + j] = b + qpv if d else b
            cl = P[3 + i, j] + h * P[3 + i, 3 + j]  # (C + hD)
            Pn[3 + i, j] = cl + qpv if d else cl
            Pn[3 + i, 3 + j] = P[3 + i, 3 + j] + qvv if d else P[3 + i, 3 + j]


@numba.njit(cache=True)
def contact(x, P, zs, vs, landed, prm):
    """The surface (zs, vs) after a substep, in place: a landed ball rides it; one crossing it moving into it
    bounces (or seats). -> (landed, bounced)."""
    r, e = prm[R], prm[E]
    if landed:
        x[2], x[5] = zs + r, vs
        for k in range(6):
            P[2, k] = 0.0
            P[k, 2] = 0.0
            P[5, k] = 0.0
            P[k, 5] = 0.0
        P[2, 2], P[5, 5] = 0.25, 100.0
        return landed, False
    if not (x[2] - r <= zs and x[5] < vs):
        return landed, False
    rel = vs - x[5]
    x[2] = zs + r
    if e * rel < prm[SEAT]:
        x[5] = vs
        return True, True
    x[5] = vs + e * rel
    for k in range(6):
        P[5, k] *= -e
    for k in range(6):
        P[k, 5] *= -e
    s, bv, bz = prm[E_SIGMA] * rel, prm[BOUNCE_V], prm[BOUNCE_Z]
    P[5, 5] += s * s + bv * bv
    P[2, 2] += bz * bz
    return False, True


@numba.njit(inline="always")
def _seg(c, tau, d):
    if d == 0:
        return c[0] + tau * (c[1] + tau * (c[2] + tau * (c[3] + tau * (c[4] + tau * c[5]))))
    return c[1] + tau * (2 * c[2] + tau * (3 * c[3] + tau * (4 * c[4] + tau * 5 * c[5])))


@numba.njit(inline="always")
def _path(t, d, n_all, first_t0, first_c, t0s, t1s, cs, tail):
    """catching/traj.py Path.at(t, d) for d 0, 1 (`tail`: z, v, t after the last segment)."""
    if n_all == 0 or t <= first_t0:
        if n_all == 0:
            return tail[0] if d == 0 else 0.0
        return _seg(first_c, first_t0 - first_t0, d)
    i = np.searchsorted(t1s, t)
    if i < t1s.size:
        return _seg(cs[i], t - t0s[i], d)
    return tail[0] + tail[1] * (t - tail[2]) if d == 0 else tail[1]


@numba.njit(cache=True)
def propagate(x, P, t0, t1, bounces, landed, prm, z_off, has, n_all, first_t0, first_c, t0s, t1s, cs, tail):
    """host/flight.py _propagate on a plan's surface (z_off + the path; `has` False: none, −∞): two buffers, swapped
    each substep (no array made in the loop)."""
    x, P, xb, Pb = x.copy(), P.copy(), np.empty(6), np.empty((6, 6))
    sub = prm[SUB]
    while t0 < t1 - 1e-12:
        h = min(sub, t1 - t0)
        substep(x, P, h, prm, xb, Pb)
        x, xb, P, Pb = xb, x, Pb, P
        t0 += h
        if has:
            zs = z_off + _path(t0, 0, n_all, first_t0, first_c, t0s, t1s, cs, tail)
            vs = _path(t0, 1, n_all, first_t0, first_c, t0s, t1s, cs, tail)
        else:
            zs, vs = -np.inf, 0.0
        landed, b = contact(x, P, zs, vs, landed, prm)
        bounces += b
    return x, P, bounces, landed


class PlanSurface:
    """Catch's plate top as its flight filter reads it (host/catch.py _surface: z_off + the plan in force, its
    rate), with that plan packed for `propagate` while the mode's _surface is `plain` (that formula): a subclass that
    overrides it is read through its own, per substep."""

    def __init__(self, mode, plain=None):
        self.mode, self.plain = mode, plain

    def __call__(self, t: float) -> tuple[float, float]:
        return self.mode._surface(t)

    def packed(self, t0: float) -> tuple | None:
        if self.plain is None or getattr(type(self.mode), "_surface", None) is not self.plain:
            return None
        path = self.mode.path
        if path is None:
            return 0.0, False, 0, 0.0, _NO_C[0], _NONE, _NONE, _NO_C, np.zeros(3)
        segs = path.segs
        t0s, t1s, cs = path.packed(t0)
        first = segs[0] if segs else None
        return (self.mode.z_off, True, len(segs), first.t0 if first else 0.0,  # (a Seg's c is read-only: another
                np.array(first.c) if first else _NO_C[0], t0s, t1s, cs,  # numba type, a second compile on the tick)
                np.array([path.state[0], path.state[1], path.t]))


_NONE, _NO_C = np.empty(0), np.zeros((1, 6))
