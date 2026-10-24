"""The ball at speed: air (drag and Magnus lift), its contact stiffened to
the impact's contact time, and the plant step split while that is short.
Shared by the kernel (balance/stepper.py) and the Python plant step (one
code: the same bits).

- Air: F = −k_d·|v|·v + k_m·(ω × v) + push, k_d = ½ρ·Cd·A, k_m = ½ρ·π·r³
  (kept, not MuJoCo's own fluid model (fluidshape ellipsoid, 2026-10-19 measured: a ping-pong
  ball, 0.3 s of flight with spin: its Cd and Magnus coefficients fitted to this law still end
  7.8 mm off — its Cd is half this one's at best fit and its lift scales differently — while this
  one is within 0.5 mm of the catching planner's catching/flight.py, tests/test_hit.py; the planner
  and the plant must be one law, and the plant's is the planner's)  (catching/flight.py's lift C_L = r|ω|/|v|, so plant and planner agree);
  ω in the world from the free joint's local angular velocity and the
  ball's quaternion now (not xmat: one step old, 0.1 rad at 1000 rad/s).
- Contact time. The ball's contact is a linear spring-damper (balance/
  ball.py): its time π/ω_d is the same at any speed, 1.6 ms at CONTACT_W.
  A real ball's is Hertzian, τ = τ_ref·(v_ref/v)^(1/5) (ASSUMED: golf
  0.45 ms at 40 m/s, ping-pong 1.0 ms at 8 m/s, catching/drop.py), so a
  33 m/s golf ball would sink 16 mm into the plate at CONTACT_W, not ~5.
  `omega`: the spring that lasts τ(v) at the approach speed v (latched
  while the ball touches nothing: a contact keeps the spring it began
  with, the one of the last free step). The approach is along the normal
  where it is known before the contact: over the plate (in its frame),
  relative to the plate's own motion there along its normal (a ball
  rolling or grazing it is slow); within two steps of the table, |v_z|;
  elsewhere (a leg, a rod, under the rim) the whole speed, so a grazing
  hit there is stiffened. Up to V_SOFT it stays CONTACT_W (Balance's drops, ≤ 0.9 m/s, are
  verified with it: unchanged, bit for bit), from V_HARD it is Hertz's,
  geometric between; never softer than CONTACT_W. Restitution is the
  damping ratio's (balance/ball.py), unchanged.
- Sub-steps. A contact needs PER_CONTACT steps to keep its e (CONTACT_W at
  the servo's 0.1 ms: 15.7); a shorter one splits the plant step into
  `subs` mj_steps (the drives' torque held, the air recomputed each): only
  while the ball is `near` the machine or the table (within two steps'
  travel), and over the plate's inside only within two steps' closing
  travel of its top, so a fall costs nothing extra until the contact.
- `touched`: the step changed the ball's velocity by more than gravity and
  the applied force can (ACC_FREE): it touched something. A ball touching
  something feels no Magnus lift (a free-flight model: a ball resting or
  rolling on the plate is as before, bit for bit).
- The parts. Every part's proxy and the table are the ball's to hit through
  bit PARTS (balance/ballworld.py; the proxies meet each other through their
  own, twin/proxies.py DYN, always). The ball meets them only while it is
  `near` the machine and not over the
  plate's inside (`before`: within its radius less the ball's and two
  steps' closing travel, its center above the top; nothing of the machine is above the
  plate's top there: tests/test_hit.py), where only the plate can be hit.
- `before` and `after` a plant step, on the state `hits` = [the spring's
  ω, touched in the last step, the ball's lowest z since `fell` read it
  (host/world.py: a ball bouncing off the table is seen there between the
  session's chunks), the parts in the world (1) or not (0)] and the
  constants B, HB, PXG, PXB (balance/ballworld.py).
"""

from __future__ import annotations

import math

import numba
import numpy as np

from source.jitcache import fresh

fresh(__file__)  # cached kernels keyed to every source they inline (source/jitcache.py)

V_SOFT, V_HARD = 1.0, 2.0  # m/s
PER_CONTACT = 15  # steps per contact at least
SUB_MAX = 8
ACC_FREE = 2.0  # m/s²: off gravity and the applied force by more: a contact
PARTS = 2  # contype bit of the machine's parts and the table (balance/ballworld.py): the ball's conaffinity takes it
REACH = 0.12  # m: the machine's parts move this far from where the model is compiled (z +92 mm at the space's top)
# B (floats): air's k_d, k_m, mass, CONTACT_W, ζ, τ, τ's v, the box (R, z_lo, z_hi, the table: m), the plate's
# radius + the ball's, the plate's top above its body (m), the plate's radius less the ball's; HB (ints): the ball's
# dof, qpos address, geom, body, the plate's body, the plate's dof; PXG: the parts' geoms; PXB: (body, its contype
# with the parts in, without) of each body they are on
KD, KM, MASS, W0, ZETA, TAU, TAU_V, BOX, RP, TOP, RIN = 0, 1, 2, 3, 4, 5, 6, 7, 11, 12, 13
# gravity is not in B: touched and after take its vector (grav)
DOF, QADR, GEOM, BODY, PLATE, PDOF = range(6)
# (B, HB and hits go on in balance/impact.py: e, μ, e_x, k, the plate's center of mass; its qpos address; the latch)


@numba.njit(cache=True)
def omega(v, w0, zeta, tau, tau_v):
    """rad/s: the contact spring for an impact at v m/s (w0: CONTACT_W; tau s at tau_v m/s)."""
    if v <= V_SOFT:
        return w0
    w = max(w0, math.pi / (tau * (tau_v / v) ** 0.2 * math.sqrt(1.0 - zeta * zeta)))
    s = min(1.0, (v - V_SOFT) / (V_HARD - V_SOFT))
    return w0 ** (1.0 - s) * w ** s


@numba.njit(cache=True)
def subs(w, dt):
    """mj_steps per plant step of dt for a contact spring of w rad/s."""
    return min(SUB_MAX, max(1, int(math.ceil(w * dt * PER_CONTACT / math.pi - 1e-9))))


@numba.njit(cache=True)
def near(qpos, qvel, o, a, dt, box):
    """The ball (qpos at a, qvel at o) within two steps' travel of the machine's bound box or the
    table (box: R, z_lo, z_hi, the table; m, the ball's radius in)."""
    v = math.sqrt(qvel[o] ** 2 + qvel[o + 1] ** 2 + qvel[o + 2] ** 2)
    pad = 2.0 * v * dt
    r = math.sqrt(qpos[a] ** 2 + qpos[a + 1] ** 2)
    z = qpos[a + 2]
    return z < box[3] + pad or r < box[0] + pad and box[1] - pad < z < box[2] + pad


@numba.njit(cache=True)
def air(qpos, qvel, o, a, kd, km, push, out):
    """out[:3] = the air's force on the ball (N, world) + push."""
    v0, v1, v2 = qvel[o], qvel[o + 1], qvel[o + 2]
    c = -kd * math.sqrt(v0 * v0 + v1 * v1 + v2 * v2)
    out[0], out[1], out[2] = c * v0 + push[0], c * v1 + push[1], c * v2 + push[2]
    lx, ly, lz = qvel[o + 3], qvel[o + 4], qvel[o + 5]
    if km != 0.0 and (lx != 0.0 or ly != 0.0 or lz != 0.0):
        w, x, y, z = qpos[a + 3], qpos[a + 4], qpos[a + 5], qpos[a + 6]  # rotate local ω by the ball's quaternion
        n = w * w + x * x + y * y + z * z
        tx, ty, tz = 2 * (y * lz - z * ly), 2 * (z * lx - x * lz), 2 * (x * ly - y * lx)
        wx = (lx + (w * tx + y * tz - z * ty) / n) if n > 0 else lx
        wy = (ly + (w * ty + z * tx - x * tz) / n) if n > 0 else ly
        wz = (lz + (w * tz + x * ty - y * tx) / n) if n > 0 else lz
        out[0] += km * (wy * v2 - wz * v1)
        out[1] += km * (wz * v0 - wx * v2)
        out[2] += km * (wx * v1 - wy * v0)


@numba.njit(cache=True)
def touched(v_before, qvel, o, f, mass, g, dt):
    """The step from v_before changed the ball's velocity by more than gravity (g, all three axes: a base
    pushed sideways tilts it, balance/external.py) and f (N) can."""
    e0 = qvel[o] - v_before[0] - (f[0] / mass + g[0]) * dt
    e1 = qvel[o + 1] - v_before[1] - (f[1] / mass + g[1]) * dt
    e2 = qvel[o + 2] - v_before[2] - (f[2] / mass + g[2]) * dt
    return math.sqrt(e0 * e0 + e1 * e1 + e2 * e2) > ACC_FREE * dt


@numba.njit(cache=True)
def local(qpos, xpos, xmat, a, p):
    """The ball's center (qpos at a) in body p's frame as last computed (Rᵀ·d; xmat row-major), m."""
    d0, d1, d2 = qpos[a] - xpos[p, 0], qpos[a + 1] - xpos[p, 1], qpos[a + 2] - xpos[p, 2]
    return (xmat[p, 0] * d0 + xmat[p, 3] * d1 + xmat[p, 6] * d2, xmat[p, 1] * d0 + xmat[p, 4] * d1 + xmat[p, 7] * d2,
            xmat[p, 2] * d0 + xmat[p, 5] * d1 + xmat[p, 8] * d2)


@numba.njit(cache=True)
def parts(hits, on, gct, bct, PXG, PXB):
    """The parts in the world (on: contype PARTS) or out of it, written only when that changes."""
    if (hits[3] != 0.0) == on:
        return
    hits[3] = 1.0 if on else 0.0
    for g in PXG:  # the bit alone: a proxy's own (twin/proxies.py DYN, its contacts with the machine) stays
        gct[g] = gct[g] | PARTS if on else gct[g] & ~PARTS
    for i in range(PXB.shape[0]):
        bct[PXB[i, 0]] = PXB[i, 1] if on else PXB[i, 2]


@numba.njit(cache=True)
def approach(qpos, qvel, xmat, B, HB, x, y, z, speed, dt):
    """m/s: how fast the ball comes at what it will touch (the module's head; x, y, z: its center in
    the plate's frame, speed: |v|): over the plate (within its radius, above its top), along the
    plate's normal relative to the plate there (its ω × r with it); within two steps of the table,
    |v_z|; elsewhere the whole speed."""
    o, p, q = HB[DOF], HB[PLATE], HB[PDOF]
    if z > B[TOP] and math.sqrt(x * x + y * y) < 0.5 * (B[RP] + B[RIN]):
        vn = ((qvel[o] - qvel[q]) * xmat[p, 2] + (qvel[o + 1] - qvel[q + 1]) * xmat[p, 5]
              + (qvel[o + 2] - qvel[q + 2]) * xmat[p, 8])
        return abs(vn - (qvel[q + 3] * y - qvel[q + 4] * x))  # the plate's ω (local) × r, along its z
    if qpos[HB[QADR] + 2] < B[BOX + 3] + 2.0 * speed * dt:
        return abs(qvel[o + 2])
    return speed


@numba.njit(cache=True)
def before(hits, qpos, qvel, xpos, xmat, solref, gct, bct, B, HB, PXG, PXB, dt, push, fb):
    """Before a plant step: the spring latched (while the last step touched nothing; the ball geom's
    solref written only when it changes), the parts in or out, the air in fb[0:3], the velocity in
    fb[3:6]. -> mj_steps."""
    o, a, g, q = HB[DOF], HB[QADR], HB[GEOM], HB[PDOF]
    x, y, z = local(qpos, xpos, xmat, a, HB[PLATE])
    speed = math.sqrt(qvel[o] ** 2 + qvel[o + 1] ** 2 + qvel[o + 2] ** 2)
    if hits[1] == 0.0:
        w = omega(approach(qpos, qvel, xmat, B, HB, x, y, z, speed, dt), B[W0], B[ZETA], B[TAU], B[TAU_V])
        if w != hits[0]:
            hits[0] = w
            solref[g, 0], solref[g, 1] = -w * w, -2.0 * B[ZETA] * w
    close = near(qpos, qvel, o, a, dt, B[BOX:BOX + 4])
    pad = 2.0 * dt * (speed + math.sqrt(qvel[q] ** 2 + qvel[q + 1] ** 2 + qvel[q + 2] ** 2)
                      + B[RP] * math.sqrt(qvel[q + 3] ** 2 + qvel[q + 4] ** 2 + qvel[q + 5] ** 2))  # two steps' closing
    inside = z > B[TOP] and math.sqrt(x * x + y * y) < B[RIN] - pad  # over the plate's inside: only the plate
    parts(hits, close and not inside, gct, bct, PXG, PXB)
    gap = z - B[TOP] - 0.5 * (B[RP] - B[RIN])  # the ball's bottom above the plate's top
    k = subs(hits[0], dt) if close and not (inside and gap > pad) else 1  # over the plate: only at it
    fb[3], fb[4], fb[5] = qvel[o], qvel[o + 1], qvel[o + 2]
    air(qpos, qvel, o, a, B[KD], B[KM] if hits[1] == 0.0 else 0.0, push, fb)
    return k


@numba.njit(cache=True)
def sub_air(hits, qpos, qvel, B, HB, push, out):
    """A sub-step's air (out[0:3]), the lift as the step's."""
    air(qpos, qvel, HB[DOF], HB[QADR], B[KD], B[KM] if hits[1] == 0.0 else 0.0, push, out)


@numba.njit(cache=True)
def after(hits, qpos, qvel, B, HB, dt, fb, grav):
    """After a plant step: touched (grav: gravity now, the vector: the base's shaking moves it, balance/external.py),
    the lowest z."""
    hits[1] = 1.0 if touched(fb[3:6], qvel, HB[DOF], fb, B[MASS], grav, dt) else 0.0
    hits[2] = min(hits[2], qpos[HB[QADR] + 2])


def bound(m, ball_geom: int, radius: float, table: float) -> np.ndarray:
    """(R, z_lo, z_hi, table) m: a box around every geom the ball can touch but the table, at the
    model's pose, grown by REACH and the ball's radius; the table's z (m) with it."""
    import mujoco  # noqa: PLC0415 — the kernels need none of it

    d = mujoco.MjData(m)
    mujoco.mj_kinematics(m, d)
    R, lo, hi = 0.0, np.inf, -np.inf
    for g in range(m.ngeom):
        hit = m.geom_conaffinity[g] & 1 or m.geom_contype[g] & 3  # the ball's contype 1, conaffinity 1 | PARTS
        if g == ball_geom or m.geom_type[g] == mujoco.mjtGeom.mjGEOM_PLANE or not hit:
            continue
        x, rb = d.geom_xpos[g], m.geom_rbound[g]
        R, lo, hi = max(R, math.hypot(x[0], x[1]) + rb), min(lo, x[2] - rb), max(hi, x[2] + rb)
    pad = REACH + radius
    return np.array([R + pad, lo - pad, hi + pad, table + radius])
