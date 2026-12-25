"""The ball's resistance to rolling on the plate, and what its unevenness does. A force on the ball's center added every mj_step, in the plate's
frame; its reaction is not put on the plate (under 0.07 N for tennis). Shared by the kernel (plant/multirate.py physics) and the Python
plant step (plant/plant.py step_py): one code.

Why not MuJoCo's rolling friction: it has one coefficient (no breakaway above the kinetic one), and its soft row creeps under a held
load: a ball resting below the threshold rolls on at 6-26 mm/s (this ball's contact, elliptic cone, 2026-12-13), where the real one
stays put for tens of seconds. The ball geom's own rolling coefficient is 0 (plant/ballbody.py).

The law: springs side by side between the ball and anchors on the plate, each dragging its anchor once it is stretched to its length (a
generalized Maxwell-slip model: Lampaert, Al-Bender, Swevers, ACC 2003; IEEE TAC 50, 1883 (2005)), and a slope under the ball.
- The give (hw/ball.py `give`): GIVES, elements that have most of the kinetic resistance N·f_k and reach their share of it only after the ball
  has rolled their length. So a ball that turns back is pulled back at first, by a spring that is the weaker the farther it swings.
- The hold: K = m(1+k)·W² (a center force F moves a rolling ball at F/(m(1+k))), critically damped, µm long. It has what the give leaves of
  the kinetic resistance (all of it for a ball without give), and up to N·(f_s − f_k) more with the time T the ball has lain: the share
  hw/ball.py `prompt` of that within ONCE_S, the other by the logarithm of T (contact aging, as dry friction's), log10(1 + T/AGE_S)/AGE_DECADES
  of it. Slipping, it loses that over WAY and not at the first micrometer: T' = −T·v/WAY, 1 at rest (rate-and-state friction's state: Ruina,
  J. Geophys. Res. 88, 10359 (1983)). A ball laid on the plate has it all.
- The relief (hw/ball.py `relief`): the ball is not round, so its center rises and falls by h as it turns: F = −N·∇h, h a sum of waves over
  the ball's own surface at the point it stands on. It gives back what it takes.
N = m·|g·n| (the quasi-static load: the plate's own acceleration is not in it). f = roll/r, the resistance as a slope: rolling, the ball
decelerates by g·f_k·cosθ/(1+k) and one that has lain holds on a tilt up to about atan(f_s), both give or take the relief's slope there. Off
the plate (flying, past the rim) nothing acts and the anchors are forgotten. State: `hits[STATE:NH]`, kept through snapshot/restore; cleared
with the rest of the ball's contact state (plant/ballworld.py unpark, park).
"""

from __future__ import annotations

import math

import numba
import numpy as np

from core.units import G_M
from hw.ball import Ball
from source.jitcache import fresh

from plant import hit
from plant.hit import BODY, DOF, MASS, PDOF, QADR, RIN, RP, TOP

fresh(__file__)

W = 100.0  # rad/s: the hold's natural frequency (W·dt ≤ 0.05)
# the give's elements: share of the kinetic resistance (the hold has the rest), length over `give` (docs/simulation.md)
GIVES = ((0.30, 0.2), (0.55, 1.0))
WAVES = 16  # in a relief
V_LAID = 0.010  # m/s: a ball that touches the plate slower than this was laid on it, and has lain
# s, and the powers of ten of it that make f_s, of a hold that grows (docs/simulation.md)
AGE_S, AGE_DECADES = 0.036, 4.1
ONCE_S = 0.1  # s: a rest this long is one; where a swing turns the ball is not held (docs/simulation.md)
WAY = 3e-4  # m: how far a ball rolls until it has lost the hold of its rest (docs/simulation.md)
LAID = AGE_S * 10**AGE_DECADES  # s: the age of a ball that holds at f_s
TOUCH = 1e-4  # m: the ball's bottom this close to the plate's top (or inside it) rests on it
PQADR = 6  # HB slot: the plate's free joint's qpos address (plant/impact.py)
# hits slots after plant/impact.py's: 1 on the plate, else 0; the hold's anchor (m); its age T (s); the give's anchors (x, y each)
STATE, AX, AY, AGE, GIVE = 12, 13, 14, 15, 16
EASED = GIVE + 2 * len(GIVES)  # LAB the part of the relief's slope that has eased (x, y)
NH = EASED + 2
KI = 17  # B slot: plant/impact.py's k
# B slots after plant/impact.py's (`constants`): the breakaway and the kinetic slope (roll/r); `prompt`; a (slope, length m) of each of the give's
# elements; the relief's waves, a row each: wave vector (3, 1/m, the ball's frame), phase, height (m); none for a round ball
FS, FK, ONCE, EL = 21, 22, 23, 24
EASE = EL + 2 * len(GIVES)  # LAB share that eases, 1/s
SEAM = EASE + 2  # LAB points of the seam, its steepest slope, its half width
PITS = SEAM + 3  # LAB their number, their half width
FAST = PITS + 2  # LAB share of the friction a fast ball loses, 1/(m/s)
RELIEF = FAST + 2
ROW = 5


def seam_points(ball: Ball, n: int = 300) -> np.ndarray:
    """LAB (n, 3) m: a tennis ball's seam in the ball's frame, turned at random by relief_seed"""
    if not ball.seam:
        return np.zeros((0, 3))
    u, b = np.linspace(0.0, 2.0 * math.pi, n, endpoint=False), 0.25
    s = np.column_stack([(1 - b) * np.cos(u) + b * np.cos(3 * u), (1 - b) * np.sin(u) - b * np.sin(3 * u), 2 * math.sqrt(b * (1 - b)) * np.sin(2 * u)])
    q, _ = np.linalg.qr(np.random.default_rng([int(ball.relief_seed), 1]).normal(size=(3, 3)))
    return ball.radius * (s / np.linalg.norm(s, axis=1)[:, None]) @ (q * np.linalg.det(q)).T


def pit_rows(ball: Ball) -> np.ndarray:
    """LAB (n, 4): middle (m, the ball's frame) and steepest slope of each pit (negative: a bump), at random places by relief_seed"""
    n = round(ball.pits_share * (ball.radius / ball.pits_w) ** 2) if ball.pits else 0
    rng = np.random.default_rng([int(ball.relief_seed), 2])
    c = rng.normal(size=(n, 3))
    return np.column_stack([ball.radius * c / np.linalg.norm(c, axis=1)[:, None], ball.pits * rng.choice([-1.0, 1.0], n)])


def constants(ball: Ball) -> np.ndarray:
    """The ball's B slots from FS on."""
    fk = ball.roll / ball.radius
    el = []
    for share, length in GIVES:
        f = share * fk if ball.give else 0.0
        el += [f, max(length * ball.give, f * G_M / ((1.0 + ball.k) * W * W))]  # (never stiffer than the hold)
    waves = np.zeros((0, ROW))
    if ball.relief:  # a Gaussian height with the correlation exp(−s²/2·relief_len²) over the ball's surface
        rng = np.random.default_rng(int(ball.relief_seed))
        k, phase = rng.normal(0.0, 1.0 / ball.relief_len, (WAVES, 3)), rng.uniform(0.0, 2.0 * math.pi, WAVES)
        waves = np.column_stack([k, phase, np.full(WAVES, ball.relief * ball.relief_len * math.sqrt(2.0 / WAVES))])
    return np.array([ball.breakaway / ball.radius, fk, ball.prompt, *el, ball.ease, 1.0 / ball.ease_s, len(points := seam_points(ball)), ball.seam, ball.seam_w, len(pits := pit_rows(ball)), ball.pits_w, 1.0 - ball.roll_fast / ball.roll if ball.roll_fast else 0.0, 1.0 / ball.roll_v, *waves.ravel(), *points.ravel(), *pits.ravel()])


def load(hits: np.ndarray, B: np.ndarray, at: np.ndarray, slope: np.ndarray) -> None:
    """The anchors of a ball that stands at `at` (m, plate frame) against a push of N·`slope`: the give carries what it can, the hold the rest."""
    push, f, length = float(np.hypot(*slope)), B[EL:EASE:2], B[EL + 1 : EASE : 2]
    grid = np.array([0.0, *length])  # (ascending, as GIVES)
    carries = np.minimum(1.0, grid[:, None] / length) @ f
    stretch = np.interp(push, carries, grid) if f.any() else 0.0
    u = slope / max(push, 1e-12)
    for i, most in enumerate(length):
        hits[GIVE + 2 * i : GIVE + 2 * i + 2] = at - u * min(stretch, most)
    hits[AX : AY + 1] = at - u * max(push - carries[-1], 0.0) * G_M / ((1.0 + B[KI]) * W * W)


@numba.njit(cache=True)
def _give(hits, B, N, x, y):
    """The give's force on a ball at (x, y), its anchors moved on, and the slope all its elements hold together."""
    fx = fy = given = 0.0
    for i in range(GIVE, EASED, 2):
        f, length = B[EL + i - GIVE], B[EL + i - GIVE + 1]
        if f == 0.0:
            continue
        given += f
        ex, ey = x - hits[i], y - hits[i + 1]
        e = math.sqrt(ex * ex + ey * ey)
        if e > length:
            ex, ey = ex * length / e, ey * length / e
            hits[i], hits[i + 1] = x - ex, y - ey
        fx, fy = fx - N * f / length * ex, fy - N * f / length * ey
    return fx, fy, given


@numba.njit(cache=True)
def _hold(hits, B, N, given, x, y, vx, vy, dt):
    """The hold's force, its anchor and its age moved on."""
    m = B[MASS]
    K, C = m * (1.0 + B[KI]) * W * W, 2.0 * m * (1.0 + B[KI]) * W
    kinetic = N * (B[FK] - given)
    lain = hits[AGE] + dt  # (from 0 it would never begin)
    aged = min(1.0, math.log10(1.0 + lain / AGE_S) / AGE_DECADES)
    aged += B[ONCE] * (min(1.0, lain / ONCE_S) - aged)
    lim = kinetic + N * (B[FS] - B[FK]) * aged
    ex, ey = x - hits[AX], y - hits[AY]
    e = math.sqrt(ex * ex + ey * ey)
    if K * e > lim:
        s = lim / (K * e)
        ex, ey = ex * s, ey * s
        hits[AX], hits[AY] = x - ex, y - ey
        hits[AGE] /= 1.0 + e * (1.0 - s) / WAY
    else:
        hits[AGE] += dt
    hx, hy = -K * ex - C * vx, -K * ey - C * vy
    mag = math.sqrt(hx * hx + hy * hy)
    if mag > lim:
        hx, hy = hx * lim / mag, hy * lim / mag
    return hx, hy


@numba.njit(cache=True)
def _downhill(B, qpos, a, r, n0, n1, n2):
    """The relief's −∇h (world) under the ball whose qpos begins at `a`, on a plate with the normal n."""
    qw, qx, qy, qz = qpos[a + 3], qpos[a + 4], qpos[a + 5], qpos[a + 6]
    sq = 2.0 / (qw * qw + qx * qx + qy * qy + qz * qz)  # the ball's axes in the world
    S00, S01, S02 = 1.0 - sq * (qy * qy + qz * qz), sq * (qx * qy - qw * qz), sq * (qx * qz + qw * qy)
    S10, S11, S12 = sq * (qx * qy + qw * qz), 1.0 - sq * (qx * qx + qz * qz), sq * (qy * qz - qw * qx)
    S20, S21, S22 = sq * (qx * qz - qw * qy), sq * (qy * qz + qw * qx), 1.0 - sq * (qx * qx + qy * qy)
    # the point it stands on, in its frame: a roll by dx moves it there by dx, so ∇h by the place is ∇h over the ball's surface
    p0 = -r * (S00 * n0 + S10 * n1 + S20 * n2)
    p1 = -r * (S01 * n0 + S11 * n1 + S21 * n2)
    p2 = -r * (S02 * n0 + S12 * n1 + S22 * n2)
    g0 = g1 = g2 = 0.0  # −∇h
    n = int(B[SEAM])
    m = int(B[PITS])
    end = len(B) - 4 * m
    at = end - 3 * n
    for i in range(end, len(B), 4):
        d0, d1, d2 = p0 - B[i], p1 - B[i + 1], p2 - B[i + 2]
        q = (d0 * d0 + d1 * d1 + d2 * d2) / (B[PITS + 1] * B[PITS + 1])
        if q < 25.0:
            c = -B[i + 3] / B[PITS + 1] * math.exp(0.5 - 0.5 * q)
            g0, g1, g2 = g0 + c * d0, g1 + c * d1, g2 + c * d2
    if n:
        near, best = 0, 1e9
        for i in range(n):
            d = (p0 - B[at + 3 * i]) ** 2 + (p1 - B[at + 3 * i + 1]) ** 2 + (p2 - B[at + 3 * i + 2]) ** 2
            if d < best:
                near, best = i, d
        a0, b0, m0 = at + 3 * ((near + 1) % n), at + 3 * ((near - 1) % n), at + 3 * near
        t0, t1, t2 = B[a0] - B[b0], B[a0 + 1] - B[b0 + 1], B[a0 + 2] - B[b0 + 2]
        d0, d1, d2 = p0 - B[m0], p1 - B[m0 + 1], p2 - B[m0 + 2]
        c = (d0 * t0 + d1 * t1 + d2 * t2) / (t0 * t0 + t1 * t1 + t2 * t2)
        d0, d1, d2 = d0 - c * t0, d1 - c * t1, d2 - c * t2
        c = -B[SEAM + 1] / B[SEAM + 2] * math.exp(0.5 - 0.5 * (d0 * d0 + d1 * d1 + d2 * d2) / (B[SEAM + 2] * B[SEAM + 2]))
        g0, g1, g2 = g0 + c * d0, g1 + c * d1, g2 + c * d2
    for i in range(RELIEF, at, ROW):
        c = B[i + 4] * math.sin(B[i] * p0 + B[i + 1] * p1 + B[i + 2] * p2 + B[i + 3])
        g0, g1, g2 = g0 + c * B[i], g1 + c * B[i + 1], g2 + c * B[i + 2]
    return S00 * g0 + S01 * g1 + S02 * g2, S10 * g0 + S11 * g1 + S12 * g2, S20 * g0 + S21 * g1 + S22 * g2


@numba.njit(cache=True)
def apply(hits, qpos, qvel, B, HB, grav, xfrc, dt):
    """Before an mj_step of `dt` s: the ball's resistance and its relief's push added to xfrc (the ball body's force, world; (nbody, 6)) and
    the anchors moved on."""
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
    fresh_ball = hits[STATE] == 0.0
    if fresh_ball:
        hits[STATE], hits[AX], hits[AY], hits[AGE] = 1.0, x, y, LAID if speed < V_LAID else 0.0
        for i in range(GIVE, EASED, 2):
            hits[i], hits[i + 1] = x, y
    N = B[MASS] * abs(grav[0] * R02 + grav[1] * R12 + grav[2] * R22)
    slip = 1.0 - B[FAST] * (1.0 - math.exp(-speed * B[FAST + 1]))
    fx, fy, given = _give(hits, B, N * slip, x, y)
    hx, hy = _hold(hits, B, N, given, x, y, vx, vy, dt)
    fx, fy = fx + hx, fy + hy
    if len(B) > RELIEF:
        w0, w1, w2 = _downhill(B, qpos, a, r, R02, R12, R22)
        sx, sy = R00 * w0 + R10 * w1 + R20 * w2, R01 * w0 + R11 * w1 + R21 * w2
        if fresh_ball:
            hits[EASED], hits[EASED + 1] = (sx, sy) if speed < V_LAID else (0.0, 0.0)
        e = 1.0 - math.exp(-dt * B[EASE + 1])
        hits[EASED], hits[EASED + 1] = hits[EASED] + (sx - hits[EASED]) * e, hits[EASED + 1] + (sy - hits[EASED + 1]) * e
        fx, fy = fx + N * (sx - B[EASE] * hits[EASED]), fy + N * (sy - B[EASE] * hits[EASED + 1])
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
