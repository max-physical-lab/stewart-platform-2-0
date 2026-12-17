"""control/estimator.py BallKF's step in numba: x F^T + a g^T and F P F^T + Q with numpy's own rounding on
this Mac (tests/test_kfkernel.py; elsewhere within a few ulp). Measured (2·10⁴ draws): Accelerate's dgemm
sums each product of the 3 × 3 (and 2 × 3) matrices along k as an fma chain fma(a2, b2, fma(a1, b1, a0·b0)),
except the third row of `FP @ F.T` (F^T a transposed view: a two-row micro-kernel's leftover row), which it
sums plainly, (a0·b0 + a1·b1) + a2·b2. F, g and Q as BallKF._fq builds them."""

from __future__ import annotations

import math

import numba

from source.jitcache import fresh

from kin.crankkernel import fma

fresh(__file__)


@numba.njit(inline="always")
def _chain(a0, a1, a2, b0, b1, b2):
    return fma(a2, b2, fma(a1, b1, a0 * b0))


@numba.njit(cache=True)
def step(x, P, a, dt, a2, bw2, vs, xo, Po):
    """BallKF._step: (x, P) a step dt on with input a (2,) held -> (xo, Po). a2, bw2: accel², bias_walk²; vs: the speed (mm/s) below
    which the bias walk is damped in proportion to the ball's speed at the step's start (0: never, the gate is 1 and the bits are
    the ungated ones, #967)."""
    gate = 1.0
    if vs > 0.0:
        gate = min(1.0, math.sqrt(x[0, 1] * x[0, 1] + x[1, 1] * x[1, 1]) / vs)
    h = dt * dt / 2
    f00, f01, f02, f10, f11, f12, f20, f21, f22 = 1.0, dt, h, 0.0, 1.0, dt, 0.0, 0.0, 1.0
    g0, g1, g2 = h, dt, 0.0
    for i in range(2):  # x F^T + outer(a, g)
        x0, x1, x2 = x[i, 0], x[i, 1], x[i, 2]
        xo[i, 0] = _chain(x0, x1, x2, f00, f01, f02) + a[i] * g0
        xo[i, 1] = _chain(x0, x1, x2, f10, f11, f12) + a[i] * g1
        xo[i, 2] = _chain(x0, x1, x2, f20, f21, f22) + a[i] * g2
    q01 = a2 * (h * dt) / dt
    Q = ((a2 * (h * h) / dt, q01, 0.0), (q01, a2 * (dt * dt) / dt, 0.0), (0.0, 0.0, bw2 * dt * gate))
    Fr = ((f00, f01, f02), (f10, f11, f12), (f20, f21, f22))
    for r in range(3):
        u0, u1, u2 = Fr[r]
        p0 = _chain(u0, u1, u2, P[0, 0], P[1, 0], P[2, 0])  # (F P)[r]
        p1 = _chain(u0, u1, u2, P[0, 1], P[1, 1], P[2, 1])
        p2 = _chain(u0, u1, u2, P[0, 2], P[1, 2], P[2, 2])
        for c in range(3):
            v0, v1, v2 = Fr[c]
            s = _chain(p0, p1, p2, v0, v1, v2) if r < 2 else p0 * v0 + p1 * v1 + p2 * v2
            Po[r, c] = s + Q[r][c]
    return xo, Po


@numba.njit(cache=True)
def replay(ts, A, a2, bw2, vs, X, PP):
    """BallKF.correct's replay: X[0], PP[0] the state at ts[0]; input A[j] held from ts[j] to ts[j + 1] -> X[j + 1],
    PP[j + 1] (a step only where ts[j + 1] > ts[j], as `correct`: else the same state)."""
    for j in range(A.shape[0]):
        if ts[j + 1] > ts[j]:
            step(X[j], PP[j], A[j], ts[j + 1] - ts[j], a2, bw2, vs, X[j + 1], PP[j + 1])
        else:
            X[j + 1], PP[j + 1] = X[j], PP[j]
