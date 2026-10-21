"""The RL policy's action set: the Balancer's own pose family, streamed at the host rate.

The policy never commands a free pose. It commands the rate at which the
plate's normal tilts, n = (sin pitch, −sin roll·cos pitch) (balance/control.py
tilt_for's n, so n·g/(1+k) is the ball's acceleration), and the host turns
it into a pose each tick exactly as the deployed Balancer does:
    pose = base + [c − R·c, roll, pitch, 0],   R = pose_rotation(roll, pitch, 0),
c the ball's pivot (balance/control.py pivot). That family, with |θ| ≤ the
ball's certified cap (Plant.tilt_cap: motion_space.json home.balance),
is what phase-1 Balance already streams, so no per-step geometry check is
needed: the RL action carries Balance's own certification.

Per tick (dt) the commanded rate w_cmd = slew·a (|a| ≤ 1) passes the
Balancer's limits on its rate w (balance/control.py `_call_py`):
- braking before the cap: the outward rate ≤ √(2·θ̈·room left);
- θ̈ ≤ lift·g/max(s, s_min): the rate changes by at most θ̈·dt (the ball
  s mm out must not be thrown off a plate falling faster than g);
- n integrates and is clipped at sin(cap).
In the Balancer's own units (a = n·g/(1+k), its w = ṅ·g/(1+k)) these are its
operations; tests/test_rl_parts.py drives both with the same rate commands.
These keep the tilt continuous (the drives follow it: the region the RL
drive model is fitted and validated in, rl/fit.py).

Units: n unitless, w 1/s, s mm, deg in poses.
"""

from __future__ import annotations

import math

import numba
import numpy as np

from balance.control import ControlSpec
from balance.estimator import G_MM
from balance.kinkernel import DEG
from host.rate import RATE
from source.jitcache import fresh

fresh(__file__)

_SPEC = ControlSpec()
SLEW, LIFT, S_MIN = _SPEC.slew, _SPEC.lift, _SPEC.s_min  # deg/s, × g, mm: the Balancer's own limits
TILT_MAX = _SPEC.tilt_max  # deg: the Balancer's spec cap (the ball's certified cap may be lower)
POLICY_HZ = 100  # decisions per second (the camera gives 120 frames/s)
PER = int(round(RATE / POLICY_HZ))  # host ticks per decision
if PER * POLICY_HZ != RATE:
    raise ValueError(f"host rate {RATE} Hz is not a multiple of the policy's {POLICY_HZ} Hz")


@numba.njit(cache=True, inline="always")
def advance(n, w, a0, a1, s, dt, cap_sin, slew, lift, s_min):
    """One host tick of one env: n (2,), w (2,) in place, from the action (a0, a1), the ball s mm from the center."""
    k = math.hypot(a0, a1)
    if k > 1.0:
        a0, a1 = a0 / k, a1 / k
    w0, w1 = slew * DEG * a0, slew * DEG * a1
    dd = lift * G_MM / max(s, s_min)  # θ̈ cap, 1/s²
    nn = math.hypot(n[0], n[1])
    if nn > 0.0:  # brake before the cap
        u0, u1 = n[0] / nn, n[1] / nn
        excess = w0 * u0 + w1 * u1 - math.sqrt(2.0 * dd * max(0.0, cap_sin - nn))
        if excess > 0.0:
            w0, w1 = w0 - excess * u0, w1 - excess * u1
    d0, d1 = w0 - w[0], w1 - w[1]
    dn = math.hypot(d0, d1)
    lim = dd * dt
    if dn > lim:
        d0, d1 = d0 * lim / dn, d1 * lim / dn
    w[0], w[1] = w[0] + d0, w[1] + d1
    n0, n1 = n[0] + w[0] * dt, n[1] + w[1] * dt
    nn = math.hypot(n0, n1)
    if nn > cap_sin:  # clipped at the cap, the rate kept (the Balancer's `_clip(a + w·dt, a_cap)`)
        n0, n1 = n0 * cap_sin / nn, n1 * cap_sin / nn
    n[0], n[1] = n0, n1


@numba.njit(cache=True, inline="always")
def roll_pitch(n0, n1):
    """deg: tilt_for's angles of the normal n."""
    pitch = math.asin(n0)
    roll = math.asin(-n1 / math.cos(pitch))
    return roll / DEG, pitch / DEG


@numba.njit(cache=True)
def pose_of(n0, n1, c, base, out):
    """out (6,) = base + [c − R·c, roll, pitch, 0] (mm, deg): Balancer's pose (balance/control.py `_call_py`'s last line)."""
    roll, pitch = roll_pitch(n0, n1)
    r, p = roll * DEG, pitch * DEG
    cr, sr, cp, sp = math.cos(r), math.sin(r), math.cos(p), math.sin(p)
    R = ((cp, sp * sr, sp * cr), (0.0, cr, -sr), (-sp, cp * sr, cp * cr))  # pose_rotation(roll, pitch, 0)
    for i in range(3):
        out[i] = base[i] + c[i] - (R[i][0] * c[0] + R[i][1] * c[1] + R[i][2] * c[2])
    out[3], out[4], out[5] = base[3] + roll, base[4] + pitch, base[5]
    return out


def pose(n, c, base) -> np.ndarray:
    """pose_of for one env, numpy in and out."""
    return pose_of(float(n[0]), float(n[1]), np.asarray(c, float), np.asarray(base, float), np.empty(6))
