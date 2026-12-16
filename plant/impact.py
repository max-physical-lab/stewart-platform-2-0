"""The ball's impacts on the plate: an event map at touchdown (Routh–Coulomb with a tangential restitution),
MuJoCo's soft contact keeping the normal. Shared by the kernel (plant/multirate.py physics) and the Python plant
step (plant/plant.py step_py): one code, the same bits.

Why. MuJoCo's soft contact damps the friction rows with the reference acceleration −b·v_slip, b = 2ζω: the damping
that sets the restitution (hw/ball.py solref; friction has no position term, so no tangential spring). Every
touch then scales the contact point's slip by exp(−2πζ/√(1−ζ²)) whatever ω and dt: 36 % of it removed for golf,
24 % for ping-pong (G0). Real balls grip: the slip is stopped and partly reversed, the tangential
restitution e_x = −(slip out)/(slip in) ≈ 0.1 for golf (Cross, Am. J. Phys. 70, 1093 (2002)), 0 for ping-pong on
a table (Nakashima et al. 2010's table law); a ball sliding through the bounce is μ-limited. solreffriction cannot
do it (a damper alone never reverses the slip), so the friction leaves the solver for the impact and the impulse
is applied at the event; the normal (its e, Hertz contact time, the plate's give: plant/hit.py) stays MuJoCo's.

The event (`strike`, before every mj_step of h): the ball over the plate's inside (its center within RIN), clear of
it (gap > 0), closing along the plate's normal faster than V_EVENT relative to the plate there, and through the
gap within this step. Then, with v the contact point's velocity relative to the plate's (the ball's ω × (−r·n),
the plate's own motion at that point), v_n = v·n, s = v − v_n·n:
    J_n = (1 + e)·|v_n|,  P = −(1 + e_x)·k/(1 + k)·s capped at μ·J_n   (per unit mass; k: I = k·m·r²)
the ball's velocity += P, its spin += (−r·n) × P / (k·r²); the plate takes −m·P at the contact point spread evenly
over the contact time π/ω_d, as the friction of the contact acts (xfrc_applied at its center of mass, step by step:
`F`, the caller takes it off after each step; all at once it was a 1–5 kN spike for 12 µs); the ball's condim drops to
1 (frictionless: the solver gives only the normal) until it separates (gap > 0, opening) or HOLD contact times
pass (a ball that stays: rolling, MuJoCo's friction back). Rigid-plate tangential response: the plate's
effective mass (≫ the ball's) is not in P. Below V_EVENT the contact is quasi-static (rolling, resting, a
hop under ~0.1 mm) and stays MuJoCo's: Balance's rolling is unchanged. Event state: `hits[LATCH:NH]`.
"""

from __future__ import annotations

import math

import numba

from source.jitcache import fresh

from plant.hit import DOF, GEOM, MASS, PDOF, QADR, RIN, RP, TOP, ZETA

fresh(__file__)

V_EVENT = 0.05  # m/s: the normal approach above which a touchdown is an impact (plant/multirate.py REST_V's)
HOLD = 2.0  # contact times (π/ω_d of the latched spring): the friction back after this even if the ball stays
CONDIM = 6  # the ball geom's (plant/ballbody.py add_ball): its friction, torsion and rolling
PQADR = 6  # HB slot after plant/hit.py's: the plate's free joint's qpos address
LATCH, LEFT, WR = 4, 5, 6  # hits slots: s left of the frictionless contact (0: none), s left of the plate's share,
NH = 12  # its wrench (6: N, N·m, world, about the plate's center of mass); hits slots (plant/hit.py's four, these)
# B slots after plant/hit.py's: e, μ, e_x, k (I = k·m·r²), the plate's center of mass in its frame (3, m)
E, MU, EX, KI, IPOS = 14, 15, 16, 17, 18
NB = 21


@numba.njit(cache=True)
def strike(hits, qpos, qvel, cdim, xplate, B, HB, h, F):
    """Before an mj_step of h: the latch released when its contact ended; else a touchdown's impulse applied (the
    module's head) -> True when F (6: the plate's force and torque this step, world, at its center of mass) was
    added to xplate (the caller subtracts it after the step). The plate's pose from its free joint now (xpos and
    xmat are a step old: a plate moving 0.3 m/s would fire the event a step early)."""
    o, a, g, q, pa = HB[DOF], HB[QADR], HB[GEOM], HB[PDOF], HB[PQADR]
    r = 0.5 * (B[RP] - B[RIN])
    X0, X1, X2 = qpos[pa], qpos[pa + 1], qpos[pa + 2]
    qw, qx, qy, qz = qpos[pa + 3], qpos[pa + 4], qpos[pa + 5], qpos[pa + 6]
    sq = 2.0 / (qw * qw + qx * qx + qy * qy + qz * qz)
    R00, R01, R02 = 1.0 - sq * (qy * qy + qz * qz), sq * (qx * qy - qw * qz), sq * (qx * qz + qw * qy)
    R10, R11, R12 = sq * (qx * qy + qw * qz), 1.0 - sq * (qx * qx + qz * qz), sq * (qy * qz - qw * qx)
    R20, R21, R22 = sq * (qx * qz - qw * qy), sq * (qy * qz + qw * qx), 1.0 - sq * (qx * qx + qy * qy)
    b0, b1, b2 = qpos[a] - X0, qpos[a + 1] - X1, qpos[a + 2] - X2
    x, y = R00 * b0 + R10 * b1 + R20 * b2, R01 * b0 + R11 * b1 + R21 * b2  # the ball's center in the plate's frame
    gap = R02 * b0 + R12 * b1 + R22 * b2 - B[TOP] - r
    n0, n1, n2 = R02, R12, R22  # the plate's normal (world)
    w0, w1, w2 = qvel[q + 3], qvel[q + 4], qvel[q + 5]  # the plate's ω (local) -> world
    pw0, pw1, pw2 = R00 * w0 + R01 * w1 + R02 * w2, R10 * w0 + R11 * w1 + R12 * w2, R20 * w0 + R21 * w1 + R22 * w2
    qw, qx, qy, qz = qpos[a + 3], qpos[a + 4], qpos[a + 5], qpos[a + 6]  # the ball's orientation now (hit.air's)
    nq = qw * qw + qx * qx + qy * qy + qz * qz
    lx, ly, lz = qvel[o + 3], qvel[o + 4], qvel[o + 5]  # its ω (local) -> world: v + 2w(u×v) + 2u×(u×v), /|q|²
    tx, ty, tz = 2 * (qy * lz - qz * ly), 2 * (qz * lx - qx * lz), 2 * (qx * ly - qy * lx)
    bw0 = lx + (qw * tx + qy * tz - qz * ty) / nq
    bw1 = ly + (qw * ty + qz * tx - qx * tz) / nq
    bw2 = lz + (qw * tz + qx * ty - qy * tx) / nq
    c0, c1, c2 = qpos[a] - r * n0, qpos[a + 1] - r * n1, qpos[a + 2] - r * n2  # the contact point
    d0, d1, d2 = c0 - X0, c1 - X1, c2 - X2
    v0 = qvel[o] + r * (bw2 * n1 - bw1 * n2) - qvel[q] - (pw1 * d2 - pw2 * d1)  # ω_b × (−r n) − ω_p × d
    v1 = qvel[o + 1] + r * (bw0 * n2 - bw2 * n0) - qvel[q + 1] - (pw2 * d0 - pw0 * d2)
    v2 = qvel[o + 2] + r * (bw1 * n0 - bw0 * n1) - qvel[q + 2] - (pw0 * d1 - pw1 * d0)
    vn = v0 * n0 + v1 * n1 + v2 * n2
    if hits[LATCH] > 0.0:
        hits[LATCH] -= h
        if gap > 0.0 and vn > 0.0 or hits[LATCH] <= 0.0:
            hits[LATCH] = 0.0
            cdim[g] = CONDIM
    elif vn < -V_EVENT and gap > 0.0 and gap + vn * h < 0.0 and x * x + y * y < B[RIN] * B[RIN]:
        _touchdown(
            hits,
            qvel,
            cdim,
            B,
            o,
            g,
            r,
            qw,
            qx,
            qy,
            qz,
            nq,
            n0,
            n1,
            n2,
            v0,
            v1,
            v2,
            vn,
            d0,
            d1,
            d2,
            R00,
            R01,
            R02,
            R10,
            R11,
            R12,
            R20,
            R21,
            R22,
        )
    if hits[LEFT] <= 0.0:
        return False
    f = min(1.0, hits[LEFT] / h)  # the last step's share: the impulse exact
    for i in range(6):
        F[i] = hits[WR + i] * f
        xplate[i] += F[i]
    hits[LEFT] = max(0.0, hits[LEFT] - h)
    return True


@numba.njit(cache=True)
def unload(xplate, fb):
    """The plate's reaction F = fb[9:15] (this step's only) off its xfrc."""
    for c in range(6):
        xplate[c] -= fb[9 + c]


@numba.njit(cache=True)
def _touchdown(
    hits,
    qvel,
    cdim,
    B,
    o,
    g,
    r,
    qw,
    qx,
    qy,
    qz,
    nq,
    n0,
    n1,
    n2,
    v0,
    v1,
    v2,
    vn,
    d0,
    d1,
    d2,
    R00,
    R01,
    R02,
    R10,
    R11,
    R12,
    R20,
    R21,
    R22,
):
    """The impulse (the module's head) on the ball now; the plate's share and the latch into hits."""
    k = B[KI]
    s0, s1, s2 = v0 - vn * n0, v1 - vn * n1, v2 - vn * n2
    f = -(1.0 + B[EX]) * k / (1.0 + k)
    P0, P1, P2 = f * s0, f * s1, f * s2
    mag, cap = math.sqrt(P0 * P0 + P1 * P1 + P2 * P2), B[MU] * (1.0 + B[E]) * -vn
    if mag > cap:
        P0, P1, P2 = P0 * cap / mag, P1 * cap / mag, P2 * cap / mag
    qvel[o], qvel[o + 1], qvel[o + 2] = qvel[o] + P0, qvel[o + 1] + P1, qvel[o + 2] + P2
    kr = k * r  # Δω = (−r n) × P / (k r²), world -> local (the conjugate rotation)
    e0, e1, e2 = (n2 * P1 - n1 * P2) / kr, (n0 * P2 - n2 * P0) / kr, (n1 * P0 - n0 * P1) / kr
    tx, ty, tz = 2 * (qz * e1 - qy * e2), 2 * (qx * e2 - qz * e0), 2 * (qy * e0 - qx * e1)  # u → −u
    qvel[o + 3] += e0 + (qw * tx - qy * tz + qz * ty) / nq
    qvel[o + 4] += e1 + (qw * ty - qz * tx + qx * tz) / nq
    qvel[o + 5] += e2 + (qw * tz - qx * ty + qy * tx) / nq
    tc = math.pi / (hits[0] * math.sqrt(1.0 - B[ZETA] * B[ZETA]))  # the contact time of the latched spring
    m = -B[MASS] / tc  # the plate's reaction spread over it, at the contact point, about its center of mass
    F0, F1, F2 = m * P0, m * P1, m * P2
    i0, i1, i2 = B[IPOS], B[IPOS + 1], B[IPOS + 2]
    a0 = d0 - (R00 * i0 + R01 * i1 + R02 * i2)
    a1 = d1 - (R10 * i0 + R11 * i1 + R12 * i2)
    a2 = d2 - (R20 * i0 + R21 * i1 + R22 * i2)
    hits[WR], hits[WR + 1], hits[WR + 2] = F0, F1, F2
    hits[WR + 3], hits[WR + 4], hits[WR + 5] = a1 * F2 - a2 * F1, a2 * F0 - a0 * F2, a0 * F1 - a1 * F0
    hits[LEFT] = tc
    cdim[g] = 1
    hits[LATCH] = HOLD * tc
