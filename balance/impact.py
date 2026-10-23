"""The ball's impacts on the plate: an event map at touchdown (Routh–Coulomb with a tangential restitution),
MuJoCo's soft contact keeping the normal. Shared by the kernel (balance/multirate.py physics) and the Python plant
step (balance/plant.py step_py): one code, the same bits.

Why. MuJoCo's soft contact damps the friction rows with the reference acceleration −b·v_slip, b = 2ζω: the damping
that sets the restitution (balance/ball.py solref; friction has no position term, so no tangential spring). Every
touch then scales the contact point's slip by exp(−2πζ/√(1−ζ²)) whatever ω and dt: 36 % of it removed for golf,
24 % for ping-pong (G0, rl/impacts.py). Real balls grip: the slip is stopped and partly reversed, the tangential
restitution e_x = −(slip out)/(slip in) ≈ 0.1 for golf (Cross, Am. J. Phys. 70, 1093 (2002)), 0 for ping-pong on
a table (Nakashima et al. 2010's table law); a ball sliding through the bounce is μ-limited. solreffriction cannot
do it (a damper alone never reverses the slip), so the friction leaves the solver for the impact and the impulse
is applied at the event; the normal (its e, Hertz contact time, the plate's give: balance/hit.py) stays MuJoCo's.

The event (`strike`, before every mj_step of h): the ball over the plate's inside (its center within RIN), clear of
it (gap > 0), closing along the plate's normal faster than V_EVENT relative to the plate there, and through the
gap within this step. Then, with v the contact point's velocity relative to the plate's (the ball's ω × (−r·n),
the plate's own motion at that point), v_n = v·n, s = v − v_n·n:
    J_n = (1 + e)·|v_n|,  P = −(1 + e_x)·k/(1 + k)·s capped at μ·J_n   (per unit mass; k: I = k·m·r²)
the ball's velocity += P, its spin += (−r·n) × P / (k·r²); the plate takes −m·P over this step at the contact
point (xfrc_applied at its center of mass; `F`, the caller takes it off after the step); the ball's condim drops to
1 (frictionless: the solver gives only the normal) until it separates (gap > 0, opening) or HOLD contact times
pass (a ball that stays: rolling, MuJoCo's friction back). Rigid-plate tangential response: the plate's
effective mass (≫ the ball's) is not in P. Below V_EVENT the contact is quasi-static (rolling, resting, a
hop under ~0.1 mm) and stays MuJoCo's: Balance's rolling is unchanged. Event state: `hits[LATCH]`, s left.
"""

from __future__ import annotations

import math

import numba

from source.jitcache import fresh

from .hit import DOF, GEOM, MASS, PDOF, PLATE, QADR, RIN, RP, TOP, ZETA, local

fresh(__file__)

V_EVENT = 0.05  # m/s: the normal approach above which a touchdown is an impact (balance/multirate.py REST_V's)
HOLD = 2.0  # contact times (π/ω_d of the latched spring): the friction back after this even if the ball stays
CONDIM = 6  # the ball geom's (balance/ball.py add_ball): its friction, torsion and rolling
LATCH = 4  # hits slot: s left of the latched impact's frictionless contact (0: none)
NH = 5  # hits slots (balance/hit.py's four, LATCH)
# B slots after balance/hit.py's: e, μ, e_x, k (I = k·m·r²), the plate's center of mass in its frame (3, m)
E, MU, EX, KI, IPOS = 14, 15, 16, 17, 18
NB = 21


@numba.njit(cache=True)
def strike(hits, qpos, qvel, xpos, xmat, cdim, xplate, B, HB, h, F):
    """Before an mj_step of h: the latch released when its contact ended; else a touchdown's impulse applied (the
    module's head) -> True when F (6: the plate's force and torque this step, world, at its center of mass) was
    added to xplate (the caller subtracts it after the step). xpos, xmat: as MuJoCo last computed them."""
    o, a, g, p, q = HB[DOF], HB[QADR], HB[GEOM], HB[PLATE], HB[PDOF]
    r = 0.5 * (B[RP] - B[RIN])
    x, y, z = local(qpos, xpos, xmat, a, p)
    gap = z - B[TOP] - r
    n0, n1, n2 = xmat[p, 2], xmat[p, 5], xmat[p, 8]  # the plate's normal (world)
    w0, w1, w2 = qvel[q + 3], qvel[q + 4], qvel[q + 5]  # the plate's ω (local) -> world
    pw0 = xmat[p, 0] * w0 + xmat[p, 1] * w1 + xmat[p, 2] * w2
    pw1 = xmat[p, 3] * w0 + xmat[p, 4] * w1 + xmat[p, 5] * w2
    pw2 = xmat[p, 6] * w0 + xmat[p, 7] * w1 + xmat[p, 8] * w2
    qw, qx, qy, qz = qpos[a + 3], qpos[a + 4], qpos[a + 5], qpos[a + 6]  # the ball's orientation now (hit.air's)
    nq = qw * qw + qx * qx + qy * qy + qz * qz
    lx, ly, lz = qvel[o + 3], qvel[o + 4], qvel[o + 5]  # its ω (local) -> world: v + 2w(u×v) + 2u×(u×v), /|q|²
    tx, ty, tz = 2 * (qy * lz - qz * ly), 2 * (qz * lx - qx * lz), 2 * (qx * ly - qy * lx)
    bw0 = lx + (qw * tx + qy * tz - qz * ty) / nq
    bw1 = ly + (qw * ty + qz * tx - qx * tz) / nq
    bw2 = lz + (qw * tz + qx * ty - qy * tx) / nq
    c0, c1, c2 = qpos[a] - r * n0, qpos[a + 1] - r * n1, qpos[a + 2] - r * n2  # the contact point
    d0, d1, d2 = c0 - xpos[p, 0], c1 - xpos[p, 1], c2 - xpos[p, 2]
    v0 = qvel[o] + r * (bw2 * n1 - bw1 * n2) - qvel[q] - (pw1 * d2 - pw2 * d1)  # ω_b × (−r n) − ω_p × d
    v1 = qvel[o + 1] + r * (bw0 * n2 - bw2 * n0) - qvel[q + 1] - (pw2 * d0 - pw0 * d2)
    v2 = qvel[o + 2] + r * (bw1 * n0 - bw0 * n1) - qvel[q + 2] - (pw0 * d1 - pw1 * d0)
    vn = v0 * n0 + v1 * n1 + v2 * n2
    if hits[LATCH] > 0.0:
        hits[LATCH] -= h
        if gap > 0.0 and vn > 0.0 or hits[LATCH] <= 0.0:
            hits[LATCH] = 0.0
            cdim[g] = CONDIM
        return False
    if not (vn < -V_EVENT and gap > 0.0 and gap + vn * h < 0.0 and x * x + y * y < B[RIN] * B[RIN]):
        return False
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
    m = -B[MASS] / h  # the plate's reaction over this step, at the contact point, about its center of mass
    F[0], F[1], F[2] = m * P0, m * P1, m * P2
    i0, i1, i2 = B[IPOS], B[IPOS + 1], B[IPOS + 2]
    a0 = c0 - xpos[p, 0] - (xmat[p, 0] * i0 + xmat[p, 1] * i1 + xmat[p, 2] * i2)
    a1 = c1 - xpos[p, 1] - (xmat[p, 3] * i0 + xmat[p, 4] * i1 + xmat[p, 5] * i2)
    a2 = c2 - xpos[p, 2] - (xmat[p, 6] * i0 + xmat[p, 7] * i1 + xmat[p, 8] * i2)
    F[3], F[4], F[5] = a1 * F[2] - a2 * F[1], a2 * F[0] - a0 * F[2], a0 * F[1] - a1 * F[0]
    for i in range(6):
        xplate[i] += F[i]
    cdim[g] = 1
    hits[LATCH] = HOLD * math.pi / (hits[0] * math.sqrt(1.0 - B[ZETA] * B[ZETA]))
    return True
