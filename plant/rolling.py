"""The ball's rolling resistance on the plate: it rolls against its kinetic one, and the longer it has lain at rest, the harder it must be
pushed to roll again. An elasto-plastic bristle (Dahl; Dupont et al., IEEE TAC 47, 787 (2002)) on the ball's center in the plate's frame, a
force on the ball added every mj_step; its reaction is not put on the plate (≤ N·f_s, 0.07 N for tennis). Shared by the kernel (plant/multirate.py physics) and the Python plant step (plant/plant.py
step_py): one code.

Why not MuJoCo's rolling friction: it has one coefficient (no breakaway above the kinetic one), and its soft row creeps under a held
load: a ball resting below the threshold rolls on at 6-26 mm/s (this ball's contact, elliptic cone, 2026-12-13), where the real one
stays put for tens of seconds. The ball geom's own rolling coefficient is 0 (plant/ballbody.py).

The law. The ball is tied to an anchor on the plate by a spring K = m(1+k)·W² (a center force F moves a rolling ball at F/(m(1+k))),
critically damped: F = −K·δ − C·v, |F| ≤ N·f. The spring's own force past N·f breaks the ball loose: the anchor is dragged after it at
δ = N·f_k/K, and f = f_k while it rolls. A ball that stops holds at first as it rolled, then harder with the logarithm of the time T it has
lain (contact aging, as dry friction's): f = f_k + (f_s − f_k)·log10(1 + T/AGE_S)/AGE_DECADES, at most f_s, which a ball laid on the plate has.
δ: the ball's center from the anchor (plate frame, in the plate's plane), v: its velocity in that frame. N = m·|g·n| (the quasi-static
load: the plate's own acceleration is not in it). f = roll/r, the resistance as a slope: the ball holds on a tilt up to atan(f)
and, rolling, decelerates by g·f_k·cosθ/(1+k) (hw/ball.py `roll`, `roll_s`). Off the plate (flying, past the rim) nothing acts and
the anchor is forgotten. State: `hits[STATE:NH]`, kept through snapshot/restore; cleared with the rest of the ball's contact state
(plant/ballworld.py unpark, park).
"""

from __future__ import annotations

import math

import numba

from source.jitcache import fresh

from plant import hit
from plant.hit import BODY, DOF, MASS, PDOF, QADR, RIN, RP, TOP

fresh(__file__)

W = 100.0  # rad/s: the bristle's natural frequency (W·dt ≤ 0.05); the breakaway deflection is f_s·g/((1+k)·W²), tens of µm
# (W = 10, 2.6 mm of give, fits the open-loop replays better but parked a closed-loop balance 14 mm off target, REAL 0.2 mm: #644)
V_LAID = 0.010  # m/s: a ball that touches the plate slower than this was laid on it, and has lain
# s, and the powers of ten of it that make f_s: 279 rests of the REAL tennis ball (docs/simulation.md)
AGE_S, AGE_DECADES = 0.036, 4.1
LAID = AGE_S * 10**AGE_DECADES  # s: the age of a ball that holds at f_s
TOUCH = 1e-4  # m: the ball's bottom this close to the plate's top (or inside it) rests on it
PQADR = 6  # HB slot: the plate's free joint's qpos address (plant/impact.py)
# hits slots after plant/impact.py's: 1 on the plate, else 0; the anchor (m); s it has lain
STATE, AX, AY, AGE, NH = 12, 13, 14, 15, 16
FS, FK, KI, NB = 21, 22, 17, 23  # B slots: the breakaway and the kinetic slope (roll/r); KI: plant/impact.py's k


@numba.njit(cache=True)
def apply(hits, qpos, qvel, B, HB, grav, xfrc, dt):
    """Before an mj_step of `dt` s: the ball's rolling resistance added to xfrc (the ball body's force, world; (nbody, 6)) and the
    anchor moved on."""
    o, a, q, pa = HB[DOF], HB[QADR], HB[PDOF], HB[PQADR]
    r = 0.5 * (B[RP] - B[RIN])
    X0, X1, X2 = qpos[pa], qpos[pa + 1], qpos[pa + 2]
    qw, qx, qy, qz = qpos[pa + 3], qpos[pa + 4], qpos[pa + 5], qpos[pa + 6]
    sq = 2.0 / (qw * qw + qx * qx + qy * qy + qz * qz)
    R00, R01, R02 = 1.0 - sq * (qy * qy + qz * qz), sq * (qx * qy - qw * qz), sq * (qx * qz + qw * qy)
    R10, R11, R12 = sq * (qx * qy + qw * qz), 1.0 - sq * (qx * qx + qz * qz), sq * (qy * qz - qw * qx)
    R20, R21, R22 = sq * (qx * qz - qw * qy), sq * (qy * qz + qw * qx), 1.0 - sq * (qx * qx + qy * qy)
    d0, d1, d2 = qpos[a] - X0, qpos[a + 1] - X1, qpos[a + 2] - X2
    x, y = R00 * d0 + R10 * d1 + R20 * d2, R01 * d0 + R11 * d1 + R21 * d2  # the ball's center in the plate's frame
    gap = R02 * d0 + R12 * d1 + R22 * d2 - B[TOP] - r
    if gap > TOUCH or gap < -r or math.sqrt(x * x + y * y) > 0.5 * (B[RP] + B[RIN]):
        hits[STATE] = 0.0
        return
    w0, w1, w2 = qvel[q + 3], qvel[q + 4], qvel[q + 5]  # the plate's ω (local) -> world
    pw0, pw1, pw2 = R00 * w0 + R01 * w1 + R02 * w2, R10 * w0 + R11 * w1 + R12 * w2, R20 * w0 + R21 * w1 + R22 * w2
    u0 = qvel[o] - qvel[q] - (pw1 * d2 - pw2 * d1)  # relative to the plate point under the center
    u1 = qvel[o + 1] - qvel[q + 1] - (pw2 * d0 - pw0 * d2)
    u2 = qvel[o + 2] - qvel[q + 2] - (pw0 * d1 - pw1 * d0)
    vx, vy = R00 * u0 + R10 * u1 + R20 * u2, R01 * u0 + R11 * u1 + R21 * u2
    speed = math.sqrt(vx * vx + vy * vy)
    if hits[STATE] == 0.0:
        hits[STATE], hits[AX], hits[AY], hits[AGE] = 1.0, x, y, LAID if speed < V_LAID else 0.0
    m = B[MASS]
    K, C = m * (1.0 + B[KI]) * W * W, 2.0 * m * (1.0 + B[KI]) * W
    N = m * abs(grav[0] * R02 + grav[1] * R12 + grav[2] * R22)
    aged = min(1.0, math.log10(1.0 + hits[AGE] / AGE_S) / AGE_DECADES)
    lim = N * (B[FK] + (B[FS] - B[FK]) * aged)
    ex, ey = x - hits[AX], y - hits[AY]
    stretch = K * math.sqrt(ex * ex + ey * ey)
    if stretch > lim:
        lim = N * B[FK]
        s = lim / stretch
        ex, ey = ex * s, ey * s
        hits[AX], hits[AY], hits[AGE] = x - ex, y - ey, 0.0
    else:
        hits[AGE] += dt
    fx, fy = -K * ex - C * vx, -K * ey - C * vy
    mag = math.sqrt(fx * fx + fy * fy)
    if mag > lim:
        fx, fy = fx * lim / mag, fy * lim / mag
    b = HB[BODY]
    xfrc[b, 0] += R00 * fx + R01 * fy
    xfrc[b, 1] += R10 * fx + R11 * fy
    xfrc[b, 2] += R20 * fx + R21 * fy


@numba.njit(cache=True)
def substep(j, hits, qpos, qvel, B, HB, push, fb, grav, xfrc, dt):
    """The ball's force for sub-step j, `dt` s long: the air anew after the first (the first's is hit.before's), then `apply`."""
    if j:
        hit.sub_air(hits, qpos, qvel, B, HB, push, fb[6:])
        xfrc[HB[BODY], 0], xfrc[HB[BODY], 1], xfrc[HB[BODY], 2] = fb[6], fb[7], fb[8]
    apply(hits, qpos, qvel, B, HB, grav, xfrc, dt)
