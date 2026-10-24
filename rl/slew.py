"""Dynamic feasibility as part of the shield: the shielded setpoint is moved toward its target no faster than the drives can follow.

A setpoint the shield passed may still ask the cranks for more than the SERVO42D can give (a step, a jitter, an integrated drift): the
plant then breaks its speed cap, saturates or falls behind (catching/trial.py limits). `step` moves the held setpoint x (pose, mm and
deg) with velocity v (pose units/s) one host tick toward the target, a second-order limiter synchronized across the six cranks through
the IK's Jacobian J (crank rad per pose unit, central differences of the closed form): the crank speed |J·v| ≤ W_LIM (and, to stop at
the target, ≤ √(2·A_LIM·|J·e|)), the crank acceleration |J·Δv|/dt ≤ A_LIM, both as the worst crank's (∞-norm) by scaling the whole
pose step, so the path stays the target's direction. Limits (`limits`): the drive model's (rl/cascade.py; docs/hardware/servo42d-model.md)
with headroom: W_LIM = HEAD_W × the F5 speed cap (RPM_MAX 2500 at the motor, 937.5°/s at the crank), A_LIM = HEAD_A × the crank
acceleration the drives reach at 75 % of that speed (the accel ceiling falls with speed: 55 k°/s² at rest, 20 k°/s² there).
The caller projects the limited pose through the static shield again (rl/shieldkern.py project_one: it stays certified).
"""

from __future__ import annotations

import math

import numba
import numpy as np

from balance.kinkernel import _core
from source.jitcache import fresh

fresh(__file__)

HEAD_W, HEAD_A = 0.75, 0.5
FD = np.array([1e-3, 1e-3, 1e-3, 1e-3, 1e-3, 1e-3])  # mm, deg: the Jacobian's central-difference steps


@numba.njit(cache=True, inline="always")
def _cranks(pose, center, K, sel, cand, ok, q) -> bool:
    _core(pose, center, K, cand, ok)
    for i in range(K.shape[0]):
        if not ok[i]:
            return False
        q[i] = cand[sel[i], i]
    return True


@numba.njit(cache=True)
def step(target, x, v, dt, w_lim, a_lim, center, K, sel, ws) -> bool:
    """x, v (6) in place one tick dt toward target (6). ws: (cand (2, 6), ok (6), J (6, 6), p (6), qa (6), qb (6)). False (x, v
    unchanged at x = target, v from the step) where the IK does not close around x: the static shield decides there."""
    cand, ok, J, p, qa, qb = ws
    for k in range(6):
        for i in range(6):
            p[i] = x[i]
        p[k] = x[k] + FD[k]
        fa = _cranks(p, center, K, sel, cand, ok, qa)
        p[k] = x[k] - FD[k]
        fb = _cranks(p, center, K, sel, cand, ok, qb)
        if not (fa and fb):
            for i in range(6):
                v[i] = (target[i] - x[i]) / dt
                x[i] = target[i]
            return False
        for i in range(6):
            J[i, k] = (qa[i] - qb[i]) / (2 * FD[k])
    E = 0.0
    for i in range(6):
        s = 0.0
        for k in range(6):
            s += J[i, k] * (target[k] - x[k])
        E = max(E, abs(s))
    sc = 0.0
    if E > 1e-12:
        sc = min(1.0, min(w_lim, math.sqrt(2.0 * a_lim * E)) * dt / E)  # the share of the error this tick may take
    A = 0.0
    for i in range(6):
        s = 0.0
        for k in range(6):
            s += J[i, k] * ((target[k] - x[k]) * sc / dt - v[k])
        A = max(A, abs(s))
    lam = 1.0 if A <= a_lim * dt else a_lim * dt / A
    for k in range(6):
        v[k] = v[k] + lam * ((target[k] - x[k]) * sc / dt - v[k])
    W = 0.0
    for i in range(6):
        s = 0.0
        for k in range(6):
            s += J[i, k] * v[k]
        W = max(W, abs(s))
    if W > w_lim:
        for k in range(6):
            v[k] *= w_lim / W
    for k in range(6):
        x[k] += v[k] * dt
    return True


@numba.njit(cache=True)
def work():
    return (np.empty((2, 6)), np.empty(6, np.bool_), np.empty((6, 6)), np.empty(6), np.empty(6), np.empty(6))


def limits(law: dict) -> tuple[float, float]:
    """(W_LIM rad/s, A_LIM rad/s²) at the crank from the drive model's constants (rl/cascade.py constants)."""
    from host.machine import RPM_MAX

    from .cascade import ceiling, constants

    c = constants(law)
    N = c["n_gear"]
    w_cap = RPM_MAX * 2 * math.pi / 60 / N
    a = ceiling(1.0, 0.75 * RPM_MAX * 2 * math.pi / 60, c["amax"], c["dw"], c["acc_t"], c["brk_t"])
    mi = np.asarray(c["minv"])
    a_crank = float(np.diag(mi).min() * N * c["j0"] * a)
    return HEAD_W * w_cap, HEAD_A * a_crank
