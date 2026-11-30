"""The balancer's law (control/balancer.py Balancer, whose docstring derives it), compiled (numba): the integral, the
LQR, the braking guard, the limits on w, the tilt and the pose about the pivot. The one implementation; its arithmetic
order (the fma chains) is kept as it was when it was checked bit for bit against the numpy it replaced, so recorded
trajectories keep their digests."""

from __future__ import annotations

import math

import numba

from source.jitcache import fresh

from kin.crankkernel import fma
from core.angle import DEG
from core.units import G_MM

fresh(__file__)


@numba.njit(inline="always")
def _clip(v0, v1, cap):
    n = math.hypot(v0, v1)
    return (v0, v1) if n <= cap else (v0 * cap / n, v1 * cap / n)


@numba.njit(inline="always")
def brake(e0, e1, v0, v1, z0, z1, wx, wy, b, w_cap, allow):
    """Brake in time. The linear law is blind to the tilt's rate cap: it arrives at the target too fast to be stopped there and
    overshoots (60 mm: by 6 mm). Closing at vc, braking at b (= guard·a_cap) needs vc²/2b to stop, plus vc·t_r/2 while the jerk cap
    takes the acceleration z from where it is to −b (t_r); if that is more than the |e| + allow left, the jerk w brakes as hard as
    allowed, in proportion over the last 5 mm of shortfall. e: from the target (mm), v: the ball's velocity -> (wx, wy)."""
    n = math.hypot(e0, e1)
    if not n < 1e-9:
        u0, u1 = e0 / n, e1 / n
        vc = -v0 * u0 + -v1 * u1
        if not vc <= 0:
            x = b - (z0 * u0 + z1 * u1)
            t_r = (x if x > 0.0 else 0.0) / w_cap
            short = vc * vc / (2 * b) + vc * t_r / 2 - (n + allow)
            y = short / 5.0
            m = w_cap * (y if y < 1.0 else 1.0) - (wx * u0 + wy * u1)
            m = m if m > 0.0 else 0.0
            wx, wy = wx + m * u0, wy + m * u1
    return wx, wy


@numba.njit(cache=True)
def step(K, r, pos, vel, bias, a, ie, w0, hold, dt, k, a_cap, w_cap, i_band, i_speed, i_dwell, guard, allow, lift, s_min, tilt_max,
         c, a_out, ie_out, w_out, hold_out, pose):
    """Balancer.__call__ with an estimate: the state (a, ie, w, hold) on by dt into the *_out, the pose into pose (6,)."""
    e0, e1 = pos[0] - r[0], pos[1] - r[1]
    i0, i1 = ie[0], ie[1]
    capped = math.hypot(a[0], a[1]) >= a_cap * 0.999
    open_s = 0.0
    if math.hypot(e0, e1) < i_band and math.hypot(vel[0], vel[1]) < i_speed and not capped:
        open_s = hold + dt
        if open_s >= i_dwell:
            i0, i1 = i0 + e0 * dt, i1 + e1 * dt
    z0, z1 = a[0] + bias[0], a[1] + bias[1]
    k0, k1, k2, k3 = -K[0], -K[1], -K[2], -K[3]
    wx = fma(k3, z0, fma(k2, vel[0], fma(k1, e0, k0 * i0)))
    wy = fma(k3, z1, fma(k2, vel[1], fma(k1, e1, k0 * i1)))
    if guard > 0:
        wx, wy = brake(e0, e1, vel[0], vel[1], z0, z1, wx, wy, guard * a_cap, w_cap, allow)
    h = math.hypot(pos[0], pos[1])
    theta_dd = lift * G_MM / (h if h > s_min else s_min)
    dw = G_MM / (1 + k) * theta_dd
    wx, wy = _clip(wx, wy, w_cap)
    n = math.hypot(a[0], a[1])
    if n > 0:  # brake before the tilt cap
        u0, u1 = a[0] / n, a[1] / n
        room = a_cap - n
        excess = (wx * u0 + wy * u1) - math.sqrt(2 * dw * (room if room > 0.0 else 0.0))
        if excess > 0:
            wx, wy = wx - excess * u0, wy - excess * u1
    d0, d1 = _clip(wx - w0[0], wy - w0[1], dw * dt)
    w_out[0], w_out[1] = w0[0] + d0, w0[1] + d1
    a_out[0], a_out[1] = _clip(a[0] + w_out[0] * dt, a[1] + w_out[1] * dt, a_cap)
    ie_out[0], ie_out[1] = i0, i1
    hold_out[0] = open_s
    tilt_pose(a_out[0], a_out[1], k, tilt_max, c, pose)


@numba.njit(cache=True)
def tilt_pose(ax, ay, k, tilt_max, c, pose):
    """control.tilt_for, then Balancer's pose: (c − pose_rotation(roll, pitch, 0) @ c, roll, pitch, 0)."""
    n0, n1 = ax * (1 + k) / G_MM, ay * (1 + k) / G_MM
    cap = math.sin(tilt_max * DEG)
    if math.hypot(n0, n1) > cap:
        hn = math.hypot(n0, n1)
        n0, n1 = n0 * cap / hn, n1 * cap / hn
    p = math.asin(n0)
    roll, pitch = math.asin(-n1 / math.cos(p)) / DEG, p / DEG
    rr, pp = roll * DEG, pitch * DEG  # kin/crank.py pose_rotation (yaw 0: cos 1, sin 0)
    sr, cr, sp, cp = math.sin(rr), math.cos(rr + 0.0), math.sin(pp), math.cos(pp + 0.0)
    cy, sy = 1.0, 0.0
    R00, R01, R02 = cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr
    R10, R11, R12 = sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr
    R20, R21, R22 = -sp, cp * sr, cp * cr
    pose[0] = c[0] - (R00 * c[0] + R01 * c[1] + R02 * c[2])
    pose[1] = c[1] - (R10 * c[0] + R11 * c[1] + R12 * c[2])
    pose[2] = c[2] - (R20 * c[0] + R21 * c[1] + R22 * c[2])
    pose[3], pose[4], pose[5] = roll, pitch, 0.0


@numba.njit(cache=True)
def executed(a, w, roll, pitch, k):
    """Anti-windup (Balancer.executed): a (2,) set in place to the acceleration of the law's own command's tilt as a
    shield downstream let it through (deg), w (2,) losing its part toward the commanded a beyond it (the integrator
    stops pushing into the clip). Below 1e-6 mm/s² of difference (the tilt round trip's rounding) nothing changes."""
    p = pitch * DEG
    x0 = math.sin(p) * G_MM / (1 + k)
    x1 = -math.sin(roll * DEG) * math.cos(p) * G_MM / (1 + k)
    d0, d1 = a[0] - x0, a[1] - x1
    n = math.hypot(d0, d1)
    if n <= 1e-6:
        return
    a[0], a[1] = x0, x1
    u0, u1 = d0 / n, d1 / n
    wu = w[0] * u0 + w[1] * u1
    if wu > 0:
        w[0], w[1] = w[0] - wu * u0, w[1] - wu * u1
