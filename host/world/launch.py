"""A launch that brings the ball from a hand to an aim point, with drag
(hw/flight.py's model: gravity, quadratic drag, Magnus lift): the
pitcher's solver (host/world/pitch.py). SI units (m, m/s, s), world Z up.

The hand H and the aim T (the ball's center where it touches the plate)
fix a vertical plane: heading ĥ along (T − H) in xy (from the hand's
azimuth when H is right above T). The launch is v0 = v_h·R_ψ ĥ + v_z ẑ, ψ
a small turn about Z that cancels a spin's sideways drift (no spin: ψ = 0).
One more number fixes the throw; each `mode` solves its unknowns by Newton
on residuals read off one batched flight (the unknowns and their finite
differences fly together: one flight.fly call per iteration):
- speed s (m/s; `high`: the lob, else the flat branch): θ (and ψ);
- elevation θ (deg): s (and ψ);
- time t (s, from release to the aim): v_h, v_z (and ψ);
- apex A (m: the center's highest z): v_h, v_z (and ψ).
The miss is the residual at the end; a launch whose miss stays above
TOL (out of reach at that speed, an apex under the hand) is refused. The
drag-free solution starts each Newton, so a ball without drag lands on the
first iteration.

Why not scipy.optimize.root (2026-10-19, on this flight model, golf, 4 cases: speed
9 and 25 m/s, time 1 and 2.5 s): hybr takes 3–4× longer (35 / 55 / 134 / 392 ms against
9 / 24 / 26 / 129 ms) because it flies one trial per call: the finite-difference columns
here fly together in one batched `fly`; and it has no refusal (a stalled residual, a launch
past v_max, a flight that never comes down) — a preview is asked for at up to 8 Hz.
"""

from __future__ import annotations

import math

import numpy as np

from hw.ball import Ball
from hw.flight import G, crossing, fly

TOL = 2e-4  # m: the largest miss a solved launch may have
SOLVER_DT = 5e-3  # s: the solver's RK4 step (its error at 20 m: < 1 µm; the crossing's interpolation < 0.1 mm)
ITERS = 25
LAUNCH_MODES = ("speed", "elevation", "time", "apex")


def _flights(H, us, unpack, spin, ball, t_max, z_stop):
    """Fly each unknown vector in `us` (n, k) from H: (t, p, v) of one batched flight.fly."""
    v0 = np.array([unpack(u) for u in us])
    return fly(np.broadcast_to(H, v0.shape), v0, ball, dt=SOLVER_DT, t_max=t_max, z_stop=z_stop, spin=spin)


def _read(t, p, v, H, T, head, side, mode, t_aim):
    """Per flight: (along, lateral, z_or_apex, time) where it comes down through T's height (or, mode
    'time', where it is at t_aim)."""
    if mode == "time":
        k = np.clip(np.searchsorted(t, t_aim), 1, len(t) - 1)
        w = (t_aim - t[k - 1]) / (t[k] - t[k - 1])
        q = p[k - 1] + w * (p[k] - p[k - 1])
        return (q[:, :2] - H[:2]) @ head, (q[:, :2] - H[:2]) @ side, q[:, 2]
    q = crossing(t, p, v, T[2])["p"]
    never = np.isnan(q[:, 0])  # never down through it (in the flight's time): far short
    along, lat = (q[:, :2] - H[:2]) @ head, (q[:, :2] - H[:2]) @ side
    return np.where(never, -1e3, along), np.where(never, 0.0, lat), p[:, :, 2].max(0)


def _guess(mode, value, d, dz, high):
    """The drag-free unknowns (and None if there is no such throw without drag)."""
    if mode == "time":
        return np.array([d / value, (dz + G * value**2 / 2) / value])
    if mode == "apex":
        up, down = value - 0.0, value - dz  # apex above the hand, above the aim
        if up < 0 or down < 0:
            return None
        vz = math.sqrt(2 * G * up)
        return np.array([d / (vz / G + math.sqrt(2 * down / G)), vz])
    if mode == "speed":
        s = value
        if d < 1e-9:
            return np.array([math.pi / 2 if high else -math.pi / 2])
        disc = s**4 - G * (G * d**2 + 2 * dz * s**2)
        if disc < 0:
            return None
        return np.array([math.atan((s**2 + (1 if high else -1) * math.sqrt(disc)) / (G * d))])
    th = math.radians(value)  # elevation
    lift = d * math.tan(th) - dz  # g t²/2 at the aim
    if d < 1e-9 or lift <= 0:
        return None
    return np.array([d / (math.cos(th) * math.sqrt(2 * lift / G))])


def solve(
    H, T, mode: str, value: float, ball: Ball, spin=None, azimuth: float = 0.0, high: bool = False, v_max: float = 80.0
) -> tuple[np.ndarray, float]:
    """(v0 (3,) m/s, miss m) of the launch from the hand H (3,) to the aim T (3,), both m;
    `azimuth` (rad) sets the plane when H is above T; no faster than v_max. Raises ValueError where
    no launch does. The launch returned is the best one flown (its miss measured, not predicted)."""
    if mode not in LAUNCH_MODES:
        raise ValueError(f"throw: the launch is set by one of {LAUNCH_MODES}")
    H, T = np.asarray(H, float), np.asarray(T, float)
    flat = T[:2] - H[:2]
    d, dz = float(np.hypot(*flat)), float(T[2] - H[2])
    head = flat / d if d > 1e-9 else -np.array([math.cos(azimuth), math.sin(azimuth)])
    side = np.array([-head[1], head[0]])
    spun = spin is not None and np.any(spin)
    if mode == "elevation" and d < 1e-9:
        raise ValueError("throw: from straight above the aim, set its speed, time or apex (not its elevation)")
    if mode == "apex":
        value = value - H[2]  # the apex above the hand
        dz_apex = value
    u0 = _guess(mode, value, d, dz, high)
    if u0 is None:
        what = {
            "apex": "the apex must be above the hand and the aim",
            "speed": "out of reach at this speed",
            "elevation": "out of reach at this elevation",
        }[mode]
        raise ValueError(f"throw: {what}")

    def unpack(u):
        psi = u[-1] if spun else 0.0
        c, s_ = math.cos(psi), math.sin(psi)
        h = c * head + s_ * side
        if mode == "speed":
            vh, vz = value * math.cos(u[0]), value * math.sin(u[0])
        elif mode == "elevation":
            th = math.radians(value)
            vh, vz = u[0] * math.cos(th), u[0] * math.sin(th)
        else:
            vh, vz = u[0], u[1]
        return np.array([vh * h[0], vh * h[1], vz])

    def residual(along, lat, z):
        r = [along - d]
        if mode == "time":
            r.append(z - T[2])
        elif mode == "apex":
            r.append(z - (H[2] + dz_apex))
        return np.array(r + ([lat] if spun else []))

    def cap(u):  # no faster than v_max: a launch speed the solver may not wander past
        s = float(np.linalg.norm(unpack(u)))
        if s <= v_max or mode == "speed":
            return u
        u = u.copy()
        if mode == "elevation":
            u[0] = math.copysign(v_max, u[0])
        else:
            u[:2] *= v_max / s
        return u

    u = cap(np.concatenate([u0, [0.0]]) if spun else u0)
    t_max = (value if mode == "time" else 30.0) + SOLVER_DT
    t_aim = value if mode == "time" else None  # (a time of 0 is refused by the caller)
    best, miss, stall = u, math.inf, 0
    for _ in range(ITERS):
        eps = np.maximum(1e-6, 1e-5 * np.abs(u))
        us = np.vstack([u, u + np.diag(eps)])
        t, p, v = _flights(H, us, unpack, spin, ball, t_max, None if t_aim else T[2] - 0.01)
        a, l, z = _read(t, p, v, H, T, head, side, mode, t_aim)
        R = np.array([residual(a[i], l[i], z[i]) for i in range(len(us))])
        if not np.isfinite(R).all():
            break
        m = float(np.linalg.norm(R[0]))
        if m < miss:
            best, miss, stall = u, m, 0
        elif (stall := stall + 1) >= 4:  # not closing in: out of reach (the turn of the range at most)
            break
        if miss < TOL / 4:
            break
        J = (R[1:] - R[0]).T / eps
        try:
            step = np.linalg.lstsq(J, -R[0], rcond=None)[0]
        except np.linalg.LinAlgError:
            break
        lim = 0.5 * (np.abs(u) + 1.0)  # a damped step: Newton far from the root overshoots the branch
        u = cap(u + np.clip(step, -lim, lim))
    if not miss < TOL:
        why = f"misses by {miss * 1e3:.0f} mm" if math.isfinite(miss) else "no flight comes down there"
        raise ValueError(f"throw: no launch reaches the aim ({mode} {value:g}; {why})")
    return unpack(best), miss
