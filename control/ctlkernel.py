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
def approach_distance(vc, a0, d, b, w_cap):
    """How far a ball closing at vc > 0 (mm/s) still travels toward the target: α0 (mm/s², + toward) held for d s, then falling at
    w_cap (mm/s³) to −b, then −b to rest. Where the closing speed reaches 0 inside a phase, that is the nearest approach (#459)."""
    if a0 < 0.0 and vc + a0 * d <= 0.0:
        return vc * vc / (-2 * a0)
    s = vc * d + a0 * d * d / 2
    vc = vc + a0 * d
    x = b + a0
    if not x > 0.0:  # already braking at b or harder: b from here on (conservative)
        return s + vc * vc / (2 * b)
    t_r = x / w_cap
    t0 = (a0 + math.sqrt(a0 * a0 + 2 * w_cap * vc)) / w_cap  # v(t) = vc + α0·t − w_cap·t²/2 reaches 0
    if t0 < t_r:
        return s + vc * t0 + a0 * t0 * t0 / 2 - w_cap * t0 * t0 * t0 / 6
    v_end = vc + a0 * t_r - w_cap * t_r * t_r / 2
    return s + vc * t_r + a0 * t_r * t_r / 2 - w_cap * t_r * t_r * t_r / 6 + v_end * v_end / (2 * b)


@numba.njit(inline="always")
def brake(e0, e1, v0, v1, z0, z1, wx, wy, b, w_cap, allow, q0, q1, dw):
    """Brake in time. The linear law is blind to the tilt's rate cap: it arrives at the target too fast to be stopped there and
    overshoots (60 mm: by 6 mm). Closing at vc with acceleration α0 toward the target, the jerk first turns from the rate now (q, mm/s³)
    to w_cap at the step's Δw bound dw, (w_cap − q·u)/dw, with α0 held for half of it (a conservative stand-in for the linear turn:
    the lift bound shrinks toward the edge, so an outward move turns slower); then the jerk cap takes the acceleration to −b
    (b = guard·a_cap) in t_r = (α0 + b)/w_cap, and v²/2b more stops it (approach_distance). If that is more than the |e| + allow left,
    the jerk w brakes as hard as allowed, in proportion over the last 5 mm of shortfall (a ball still accelerating toward the target
    gains speed through the turn, which an α0 = 0 model missed: a 175 mm move overshot off the plate, #459).
    e: from the target (mm), v: the ball's velocity -> (wx, wy)."""
    n = math.hypot(e0, e1)
    if not n < 1e-9:
        u0, u1 = e0 / n, e1 / n
        vc = -v0 * u0 + -v1 * u1
        if not vc <= 0:
            turn = w_cap - (q0 * u0 + q1 * u1)  # (the braking jerk is +w_cap along u)
            if dw > 0.0:
                d = (turn if turn > 0.0 else 0.0) / dw / 2  # s α0 holds
                short = approach_distance(vc, -(z0 * u0 + z1 * u1), d, b, w_cap) - (n + allow)
            else:  # no lift: w cannot turn at all, so no stop is planned short of the target: brake as hard as allowed
                short = math.inf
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
    ff,
    use_ff,
):
    """Balancer.__call__ with an estimate: the state (a, ie, w, hold, capped) on by dt into the *_out (hold_out: [hold, capped]), the
    pose into pose (6,). `capped`: the tilt cap's brake held w last tick (the integral waits). dt_prev: the tick before (s), so a step's
    change of w is held over the runtime guard's own Δt, (dt + dt_prev)/2 (host/safety/accel.py guard_reading). dw_crank (mm/s⁴): the
    crank's bound on ẇ (control/feasible.py; inf: none). ff (mm/s³, 2): the feedforward added to the LQR's w when use_ff (a reference's
    jerk, control/balancer.py set_reference); with use_ff False nothing is added, so the fixed-target law is unchanged bit for bit."""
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
    if use_ff:
        wx = wx + ff[0]
        wy = wy + ff[1]
    h = math.hypot(pos[0], pos[1])
    theta_dd = lift * G_MM / (h if h > s_min else s_min)
    dw_ball = G_MM / (1 + k) * theta_dd
    dw = dw_ball if dw_ball < dw_crank else dw_crank
    if guard > 0:
        wx, wy = brake(e0, e1, vel[0], vel[1], z0, z1, wx, wy, guard * a_cap, w_cap, allow, w0[0], w0[1], dw)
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
    if not n > 0:  # no radial direction (cap_brake never brakes at a = 0: kept for any other caller)
        return _clip(d0, d1, lim)
    u0, u1 = ax / n, ay / n
    r = d0 * u0 + d1 * u1
    r = r if r <= lim else lim
    r = r if r >= -lim else -lim
    t0, t1 = d0 - (d0 * u0 + d1 * u1) * u0, d1 - (d0 * u0 + d1 * u1) * u1
    t0, t1 = _clip(t0, t1, math.sqrt(lim * lim - r * r))
    return r * u0 + t0, r * u1 + t1


@numba.njit(inline="always")
def stop_rate(room, dwb, T):
    """The fastest rate (mm/s³) a can close on a mark `room` mm/s² away and still stop on it, its rate falling by at most dwb·T a
    tick of T s (a moves by w·T): from rate n·δ, δ = dwb·T, it stops within δ·T·n(n+1)/2, so dwb·T·(√(¼ + 2·room/(dwb·T²)) − ½);
    T = 0 the continuous √(2·dwb·room); dwb ≤ 0: 0. The tilt cap's brake (cap_brake) and the level return (Balancer._level) both stop by it."""
    room = room if room > 0.0 else 0.0
    if dwb <= 0:  # no rate change allowed: only a rate of 0 stops (a NaN passes on)
        return 0.0
    if T > 0:
        return dwb * T * (math.sqrt(0.25 + 2 * room / (dwb * T * T)) - 0.5)
    return math.sqrt(2 * dwb * room)


@numba.njit(inline="always")
def cap_brake(ax, ay, wx, wy, vx, vy, a_cap, dwb, T):
    """The tilt cap's brake in discrete time on the target (wx, wy) and the rate now (vx, vy) -> (wx, wy, 1.0 if it brakes else 0.0):
    it brakes while either is outward past the stop's rate (a target under it with the rate still over spent the step on the tangent
    and fell behind the stop: #424). Each tick a moves by w·T and the outward rate
    can fall by at most δ = dwb·T: the outward rate is held to stop_rate of the room left to a_cap (the continuous √(2·dwb·room)
    overshot by up to a tick's step and the cap then stopped the tilt in one tick: #424). T: the longer of the last two ticks (a stop
    planned on longer ticks ends sooner)."""
    n = math.hypot(ax, ay)
    if not n > 0:
        return wx, wy, 0.0
    u0, u1 = ax / n, ay / n
    # planned one least step (dwb·T²) short: stop_rate's step count is fractional, a real stop is whole ticks (#424)
    top = stop_rate(a_cap - n - dwb * T * T, dwb, T)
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
