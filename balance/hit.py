"""The ball at speed: air (drag and Magnus lift), its contact stiffened to
the impact's contact time, and the plant step split while that is short.
Shared by the kernel (balance/stepper.py) and the Python plant step (one
code: the same bits).

- Air: F = −k_d·|v|·v + k_m·(ω × v) + push, k_d = ½ρ·Cd·A, k_m = ½ρ·π·r³
  (catching/flight.py's lift C_L = r|ω|/|v|, so plant and planner agree);
  ω in the world from the free joint's local angular velocity and the
  ball's quaternion now (not xmat: one step old, 0.1 rad at 1000 rad/s).
- Contact time. The ball's contact is a linear spring-damper (balance/
  ball.py): its time π/ω_d is the same at any speed, 1.6 ms at CONTACT_W.
  A real ball's is Hertzian, τ = τ_ref·(v_ref/v)^(1/5) (ASSUMED: golf
  0.45 ms at 40 m/s, ping-pong 1.0 ms at 8 m/s, catching/drop.py), so a
  33 m/s golf ball would sink 16 mm into the plate at CONTACT_W, not ~5.
  `omega`: the spring that lasts τ(v) at the approach speed v (latched
  while the ball touches nothing: a contact keeps the spring it began
  with). Up to V_SOFT it stays CONTACT_W (Balance's drops, ≤ 0.9 m/s, are
  verified with it: unchanged, bit for bit), from V_HARD it is Hertz's,
  geometric between; never softer than CONTACT_W. Restitution is the
  damping ratio's (balance/ball.py), unchanged.
- Sub-steps. A contact needs PER_CONTACT steps to keep its e (CONTACT_W at
  the servo's 0.1 ms: 15.7); a shorter one splits the plant step into
  `subs` mj_steps (the drives' torque held, the air recomputed each): only
  while the ball is `near` the machine or the table (within two steps'
  travel), so a long fall costs nothing extra.
- `touched`: the step changed the ball's velocity by more than gravity and
  the applied force can (ACC_FREE): it touched something.
"""

from __future__ import annotations

import math

import numba
import numpy as np

from . import jitcache

jitcache.fresh(__file__)

V_SOFT, V_HARD = 1.0, 2.0  # m/s
PER_CONTACT = 15  # steps per contact at least
SUB_MAX = 8
ACC_FREE = 2.0  # m/s²: off gravity and the applied force by more: a contact
REACH = 0.08  # m: the machine's parts move this far from where the model is compiled (±25 mm, 15° at the rim)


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
def touched(v_before, qvel, o, f, mass, gz, dt):
    """The step from v_before changed the ball's velocity by more than gravity (gz) and f (N) can."""
    e0 = qvel[o] - v_before[0] - f[0] / mass * dt
    e1 = qvel[o + 1] - v_before[1] - f[1] / mass * dt
    e2 = qvel[o + 2] - v_before[2] - (f[2] / mass + gz) * dt
    return math.sqrt(e0 * e0 + e1 * e1 + e2 * e2) > ACC_FREE * dt


@numba.njit(cache=True)
def latch(hit, qvel, o, solref, g, w0, zeta, tau, tau_v):
    """Before a step: while the last touched nothing, the spring for the approach now (written to
    the ball geom's solref only when it changes)."""
    if hit[1] == 0.0:
        v = math.sqrt(qvel[o] ** 2 + qvel[o + 1] ** 2 + qvel[o + 2] ** 2)
        w = omega(v, w0, zeta, tau, tau_v)
        if w != hit[0]:
            hit[0] = w
            solref[g, 0], solref[g, 1] = -w * w, -2.0 * zeta * w


def bound(m, ball_geom: int, radius: float, table: float) -> np.ndarray:
    """(R, z_lo, z_hi, table) m: a box around every geom the ball can touch but the table, at the
    model's pose, grown by REACH and the ball's radius; the table's z (m) with it."""
    import mujoco  # noqa: PLC0415 — the kernels need none of it

    d = mujoco.MjData(m)
    mujoco.mj_kinematics(m, d)
    R, lo, hi = 0.0, np.inf, -np.inf
    for g in range(m.ngeom):
        if g == ball_geom or m.geom_type[g] == mujoco.mjtGeom.mjGEOM_PLANE or not (m.geom_contype[g] & 2 or m.geom_conaffinity[g] & 1):
            continue
        x, rb = d.geom_xpos[g], m.geom_rbound[g]
        R, lo, hi = max(R, math.hypot(x[0], x[1]) + rb), min(lo, x[2] - rb), max(hi, x[2] + rb)
    pad = REACH + radius
    return np.array([R + pad, lo - pad, hi + pad, table + radius])
