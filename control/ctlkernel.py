"""The balancer's law (control/balancer.py Balancer, whose docstring derives it), compiled (numba): the integral, the
LQR, the braking guard, the limits on w, the tilt and the pose about the pivot. The one implementation; its arithmetic
order (the fma chains) is kept as it was when it was checked bit for bit against the numpy it replaced, so recorded
trajectories keep their digests."""

from __future__ import annotations

import math

import numba

from source.jitcache import fresh

from kin.crankkernel import fma, rpy_matrix
from core.angle import DEG
from core.units import G_MM

fresh(__file__)


CAP_BRAKE = 0.8  # the share of the brake's ẇ bound its stop is planned on: the rest absorbs a step's Δw over the guard's Δt being
# shorter than the planned tick (sim 1.25 vs 1.3 ms; real catch-up ticks) and the cap's direction turning under a tangential w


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
def step(
    K,
    r,
    pos,
    vel,
    bias,
    a,
    ie,
    w0,
    hold,
    capped,
    dt,
    dt_prev,
    k,
    a_cap,
    w_cap,
    i_band,
    i_speed,
    i_dwell,
    guard,
    allow,
    lift,
    s_min,
    dw_crank,
    tilt_max,
    c,
    a_out,
    ie_out,
    w_out,
    hold_out,
    pose,
):
    """Balancer.__call__ with an estimate: the state (a, ie, w, hold, capped) on by dt into the *_out (hold_out: [hold, capped]), the
    pose into pose (6,). `capped`: the tilt cap's brake held w last tick (the integral waits). dt_prev: the tick before (s), so a step's
    change of w is held over the runtime guard's own Δt, (dt + dt_prev)/2 (host/safety/accel.py guard_reading). dw_crank (mm/s⁴): the
    crank's bound on ẇ (control/feasible.py; inf: none)."""
    e0, e1 = pos[0] - r[0], pos[1] - r[1]
    i0, i1 = ie[0], ie[1]
    open_s = 0.0
    if math.hypot(e0, e1) < i_band and math.hypot(vel[0], vel[1]) < i_speed and not capped > 0:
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
    dw_ball = G_MM / (1 + k) * theta_dd
    dw = dw_ball if dw_ball < dw_crank else dw_crank
    dwb = dw_crank if dw_crank < math.inf else dw  # the cap's brake may use all the crank allows (the cap before a hop)
    wx, wy = _clip(wx, wy, w_cap)
    braking = cap_brake(a[0], a[1], wx, wy, w0[0], w0[1], a_cap, CAP_BRAKE * dwb, dt if dt > dt_prev else dt_prev)
    if braking[2] > 0:  # the stop takes the step's whole Δw first, the tangential change what is left (it ate the stop's share: #424)
        d0, d1 = _radial_first(a[0], a[1], braking[0] - w0[0], braking[1] - w0[1], dwb * (dt + dt_prev) / 2)
    else:
        d0, d1 = _clip(wx - w0[0], wy - w0[1], dw * (dt + dt_prev) / 2)
    w_out[0], w_out[1] = w0[0] + d0, w0[1] + d1
    a0, a1 = a[0] + w_out[0] * dt, a[1] + w_out[1] * dt
    n1 = math.hypot(a0, a1)
    if n1 > a_cap:  # the last resort (the brake plans not to): stopped on the cap, the outward rate dropped with it
        u0, u1 = a0 / n1, a1 / n1
        a0, a1 = a0 * a_cap / n1, a1 * a_cap / n1
        out = w_out[0] * u0 + w_out[1] * u1
        if out > 0:
            w_out[0], w_out[1] = w_out[0] - out * u0, w_out[1] - out * u1
        braking = (0.0, 0.0, 1.0)
    a_out[0], a_out[1] = a0, a1
    ie_out[0], ie_out[1] = i0, i1
    hold_out[0], hold_out[1] = open_s, braking[2]
    tilt_pose(a_out[0], a_out[1], k, tilt_max, c, pose)


@numba.njit(inline="always")
def _radial_first(ax, ay, d0, d1, lim):
    """The change (d0, d1) of w within |d| ≤ lim, its part along a (radial) kept first, the tangential part in what is left."""
    n = math.hypot(ax, ay)
    u0, u1 = ax / n, ay / n
    r = d0 * u0 + d1 * u1
    r = r if r <= lim else lim
    r = r if r >= -lim else -lim
    t0, t1 = d0 - (d0 * u0 + d1 * u1) * u0, d1 - (d0 * u0 + d1 * u1) * u1
    t0, t1 = _clip(t0, t1, math.sqrt(lim * lim - r * r))
    return r * u0 + t0, r * u1 + t1


@numba.njit(inline="always")
def cap_brake(ax, ay, wx, wy, vx, vy, a_cap, dwb, T):
    """The tilt cap's brake in discrete time on the target (wx, wy) and the rate now (vx, vy) -> (wx, wy, 1.0 if it brakes else 0.0):
    it brakes while either is outward past the stop's rate (a target under it with the rate still over spent the step on the tangent
    and fell behind the stop: #424). Each tick a moves by w·T and the outward rate
    can fall by at most δ = dwb·T, so from rate n·δ a stops within δ·T·n(n+1)/2: the outward rate is held to
    dwb·T·(√(¼ + 2·room/(dwb·T²)) − ½), the room left to a_cap (the continuous √(2·dwb·room) overshot by up to a tick's step and the
    cap then stopped the tilt in one tick: #424). T: the longer of the last two ticks (a stop planned on longer ticks ends sooner)."""
    n = math.hypot(ax, ay)
    if not n > 0:
        return wx, wy, 0.0
    u0, u1 = ax / n, ay / n
    room = a_cap - n
    room = room if room > 0.0 else 0.0
    if T > 0:
        top = dwb * T * (math.sqrt(0.25 + 2 * room / (dwb * T * T)) - 0.5)
    else:
        top = math.sqrt(2 * dwb * room)
    excess = (wx * u0 + wy * u1) - top
    if excess > 0:
        return wx - excess * u0, wy - excess * u1, 1.0
    return wx, wy, 1.0 if vx * u0 + vy * u1 > top else 0.0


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
    # the kernel's one convention; yaw is 0 (the balancer commands no yaw), whose sin and cos are exact (0, 1)
    R00, R01, R02, R10, R11, R12, R20, R21, R22 = rpy_matrix(roll, pitch, 0.0)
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
