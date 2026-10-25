"""Dynamic feasibility as part of the shield: the shielded setpoint is moved toward its target no faster than the drives can follow.

A setpoint the shield passed may still ask the cranks for more than the SERVO42D can give (a step, a jitter, an integrated drift): the
plant then breaks its speed cap, saturates or falls behind (catching/trial.py limits). `step` moves the held setpoint x (pose, mm and
deg) with velocity v (pose units/s) one host tick toward the target, a second-order limiter synchronized across the six cranks through
the IK's Jacobian J (crank rad per pose unit, central differences of the closed form): the crank speed |J·v| ≤ W_LIM (and, to stop at
the target, ≤ √(2·A_LIM·|J·e|)), the crank acceleration |J·Δv|/dt ≤ A_LIM, both as the worst crank's (∞-norm) by scaling the whole
pose step, so the path stays the target's direction. Limits (`limits`): the drive model's (rl/cascade.py; docs/hardware/servo42d-model.md)
with headroom: W_LIM = HEAD_W × the F5 speed cap (RPM_MAX 2500 at the motor, 937.5°/s at the crank), A_LIM = HEAD_A × the crank
acceleration the drives reach at 75 % of that speed (the accel ceiling falls with speed: 55 k°/s² at rest, 20 k°/s² there).
`guarded` keeps the limited setpoint inside the static shield without a jump: the feasible set is not convex, so a limited step from
one admitted pose toward another can leave it, and projecting it back (a pull toward the safe pose) moved the setpoint up to ~70 mm in a
tick (the speed cap broken 40× over); instead the projected step is taken only within the speed limit (a slide along the wall),
else the step is cut back along itself to the last admitted point (catching/shieldkern.py `admits`, bisection), the velocity with it. Only where the held pose is itself outside (an episode's first tick) is it projected.
"""

from __future__ import annotations

import math

import numba
import numpy as np

from balance.kinkernel import _core
from source.jitcache import fresh

from .shieldkern import admits, project_one

fresh(__file__)

HEAD_W, HEAD_A = 0.75, 0.9  # the planner's grid (stage-3 mix, 256 ep): A 0.5 cost it 60 → 54 %, A ≥ 0.7 nothing; W never binds it (0.75 = 0.95 at A 0.9), so the speed headroom is kept
GEAR = 16.0  # the gearbox ratio (rig.json gearbox.ratio; tests/test_catch_filter.py checks it)
A_CRANK = 350.93  # rad/s² at the crank: the acceleration the drives reach at 75 % of RPM_MAX, from design/out/rl/law.json (rl/fit.py's fit of the
# SERVO42D model, 2026-10-25 law): min diag(M⁻¹) · GEAR · J0 · `cascade.ceiling` at 0.75 · RPM_MAX (limits below). Frozen so the live host does not read the
# fitted law (a gitignored study output); tests/test_catch_filter.py re-derives it from the law when there is one (within 10 %: the other fit in
# tests/rl_law.json gives 320 — the margin A 0.9 of the grid, A ≥ 0.7 costs the planner nothing)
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
    """x, v (6) in place one tick dt toward target (6). ws: catching/slew.py work(). False (x held, v 0) where the IK does not close
    around x (the Jacobian's differences step out of reach): the setpoint waits there rather than jump."""
    cand, ok, J, p, qa, qb = ws[0], ws[1], ws[2], ws[3], ws[4], ws[5]
    for k in range(6):
        for i in range(6):
            p[i] = x[i]
        p[k] = x[k] + FD[k]
        fa = _cranks(p, center, K, sel, cand, ok, qa)
        p[k] = x[k] - FD[k]
        fb = _cranks(p, center, K, sel, cand, ok, qb)
        if not (fa and fb):
            for i in range(6):
                v[i] = 0.0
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
    h = 1.0  # the linearised speed (J) can read low where the IK bends (near its reach, the cranks go as a root of the distance: a held pose
    if _cranks(x, center, K, sel, cand, ok, qa):  # 100 mm out moved a crank 1030°/s, 1.5× the limit, at 0.05 mm a tick): the step is checked on the
        for _ in range(12):  # exact cranks, halved until the worst crank's move is within the limit (a pose that does not close: halved too)
            for k in range(6):
                p[k] = x[k] + h * v[k] * dt
            if _cranks(p, center, K, sel, cand, ok, qb):
                D = 0.0
                for i in range(6):
                    D = max(D, abs(qb[i] - qa[i]))
                if D <= w_lim * dt * (1.0 + 1e-9):
                    break
            h *= 0.5
        else:
            h = 0.0
    for k in range(6):
        v[k] *= h
        x[k] += v[k] * dt
    return True


@numba.njit(cache=True)
def guarded(target, x, v, dt, w_lim, a_lim, base, lim, zs, azs, ds, V, center, K, sel, lo, hi, G, ws, ls, out):
    """`step`, then out (7) = x kept admitted: where the step left the shield, its projection (a slide along the wall) if that is
    admitted within the speed limit (scaled to it), else the step cut back to the last admitted point (bisection); v = the move / dt."""
    prev = ls[6]
    for i in range(6):
        prev[i] = x[i]
    step(target, x, v, dt, w_lim, a_lim, center, K, sel, ls)
    if not admits(x, lim, zs, azs, ds, V, center, K, sel, lo, hi, G, ws):
        if admits(prev, lim, zs, azs, ds, V, center, K, sel, lo, hi, G, ws):
            nx, J = ls[3], ls[2]
            project_one(x.copy(), base, lim, zs, azs, ds, V, center, K, sel, lo, hi, G, ws, out)  # first: slide along the wall
            D = 0.0
            for i in range(6):
                q = 0.0
                for k in range(6):
                    q += J[i, k] * (out[k] - prev[k])
                D = max(D, abs(q))
            sc = 1.0 if D <= w_lim * dt else w_lim * dt / D
            for i in range(6):
                nx[i] = prev[i] + sc * (out[i] - prev[i])
            if admits(nx, lim, zs, azs, ds, V, center, K, sel, lo, hi, G, ws):
                for i in range(6):
                    v[i] = (nx[i] - prev[i]) / dt
                    x[i] = out[i] = nx[i]
                out[6] = 0.0
                return
            a, b = 0.0, 1.0
            for _ in range(16):
                m = 0.5 * (a + b)
                for i in range(6):
                    nx[i] = prev[i] + m * (x[i] - prev[i])
                if admits(nx, lim, zs, azs, ds, V, center, K, sel, lo, hi, G, ws):
                    a = m
                else:
                    b = m
            for i in range(6):
                x[i] = prev[i] + a * (x[i] - prev[i])
                v[i] = (x[i] - prev[i]) / dt
        else:
            project_one(x.copy(), base, lim, zs, azs, ds, V, center, K, sel, lo, hi, G, ws, out)
            for i in range(6):
                x[i] = out[i]
    for i in range(6):
        out[i] = x[i]
    out[6] = 0.0


@numba.njit(cache=True)
def work():
    """step's and guarded's scratch: cand (2, 6), ok (6), J (6, 6), p (6), qa (6), qb (6), prev (6)."""
    return (np.empty((2, 6)), np.empty(6, np.bool_), np.empty((6, 6)), np.empty(6), np.empty(6), np.empty(6), np.empty(6))


def frozen(RPM_MAX: float) -> tuple[float, float]:
    """(W_LIM, A_LIM) rad/s and rad/s² at the crank from the frozen constants (the live host's: `limits` derives them from a fitted law)."""
    return HEAD_W * RPM_MAX * 2 * math.pi / 60 / GEAR, HEAD_A * A_CRANK
