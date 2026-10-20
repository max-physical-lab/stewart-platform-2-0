"""The sideways slide (catching/intercept.py, and any mode that meets a ball at a point: Return):
`contact_xy` predicts where the ball's flight crosses a height, `reach` is how far the level plate may
slide there (the certified rays of motion_space.json home.lateral, catching/lateral.py), `band` the
heights where it may stand at given radii, `slide` plans the sideways quintics (pose x, y) that arrive
there at rest before the contact, within the reach at every height the heave plan passes and within
A_LAT sideways and, with the heave, CRANK_SHARE of the cranks' rate cap (crank_ok, shared with the steering
tilt's check); when none fits within MAX_TRIES it brakes to rest. Its work a frame is bounded: MAX_TRIES ×
MAX_JAC × 2 IK solves at most.
"""

from __future__ import annotations

import math

import numpy as np

from host.machine import RPM_MAX

from .machine import SPEED_SHARE, assets, crank_rate, ik, z_range
from .oracle import path_until
from .traj import Path

A_LAT = 15000.0  # mm/s²: sideways planned acceleration (the heave plans 30 000 along z at the same time)
CRANK_SHARE = SPEED_SHARE  # of the host's crank-rate cap for the heave and the slide together (the planners' share)
MAX_JAC = 10  # samples a crank-rate check reads at most (evenly spread, and the fastest): a bounded cost a frame
MAX_TRIES = 12  # slides `slide` checks before it brakes (the same bound)
EPS = 1e-3  # s: the IK's central difference along the pose rate (crank_ok)
MARGIN = 3.0  # mm inside the certified rays: the polygon between them is interpolated (module doc)
FREE = 0.5  # s a slide may take when no contact is planned
GUARD = 0.03  # s: the slide ends this long before the first contact (an estimate's 3σ of t)
DT = 2e-3  # s between the samples a slide is checked at


_TABLE: list = [None, None]  # (the motion space it was read from, (z, az, r))


def _table() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    """home.lateral as arrays, re-read when catching/machine.py's assets() is (a rebuild: fresh(), refresh())."""
    ms = assets()[1]
    if _TABLE[0] is not ms:
        lat = ms["home"].get("lateral")
        if lat is None:
            raise RuntimeError("motion_space.json has no home.lateral: run `uv run python -m catching.lateral` "
                               "(npm run space's step)")
        _TABLE[:] = [ms, (np.asarray(lat["z"]), np.asarray(lat["az"]), np.asarray(lat["r"]))]
    return _TABLE[1]


def reach(z, az) -> np.ndarray:
    """mm the level plate may slide from the centre line at height z toward azimuth az (deg): the
    smaller of the two certified rays around az at each of the two heights around z, less MARGIN
    (0 outside the table's heights)."""
    zs, azs, r = _table()
    z, az = np.broadcast_arrays(np.asarray(z, float), np.asarray(az, float) % 360.0)
    step = azs[1] - azs[0]
    j = (az // step).astype(int) % len(azs)
    i = np.clip(np.searchsorted(zs, z) - 1, 0, len(zs) - 2)
    out = np.minimum.reduce([r[i, j], r[i, (j + 1) % len(azs)], r[i + 1, j], r[i + 1, (j + 1) % len(azs)]])
    return np.where((z >= zs[0]) & (z <= zs[-1]), np.maximum(out - MARGIN, 0.0), 0.0)


def band(z0: float, *reqs: tuple[float, float]) -> tuple[float, float] | None:
    """The z interval around z0 (1 mm steps, within z_range) where every (d, az) in `reqs` is within
    reach: the plate may stand d mm out toward az anywhere in it. None: not even at z0."""
    lo, hi = z_range()
    zs = np.arange(math.ceil(lo), math.floor(hi) + 1.0)
    ok = np.ones(zs.size, bool)
    for d, az in reqs:
        ok &= reach(zs, az) >= d
    i = int(np.clip(np.searchsorted(zs, z0), 0, zs.size - 1))
    if not ok[i]:
        return None
    a, b = i, i
    while a > 0 and ok[a - 1]:
        a -= 1
    while b < zs.size - 1 and ok[b + 1]:
        b += 1
    return float(zs[a]), float(zs[b])


def contact_xy(est: dict, t_c: float) -> np.ndarray:
    """The ball's world x, y (mm) at time t_c on its estimated flight (drag over the fall is a small
    share of the sideways speed: a straight line)."""
    return est["pos"][:2] + est["vel"][:2] * (t_c - est["t"])


def _ok(xs: Path, ys: Path, t0: float, t1: float, z: Path) -> bool:
    t, x = xs.span(t0, DT)
    _, y = ys.span(t0, DT)
    tz, zz = z.span(t0, DT) if z.t > t0 else (np.array([t0]), np.zeros((3, 1)) + [[z.at(t0)], [0], [0]])
    zt, vz = np.interp(t, tz, zz[0]), np.interp(t, tz, zz[1], right=0.0)  # (a heave plan ends at rest)
    r, az = np.hypot(x[0], y[0]), np.degrees(np.arctan2(y[0], x[0]))
    if (r > reach(zt, az) + 1e-9).any() or (np.hypot(x[2], y[2]) > 1.01 * A_LAT).any():
        return False
    k = np.flatnonzero(np.hypot(x[1], y[1]) > 1e-6)
    if not k.size:
        return True
    zero = np.zeros(k.size)
    return crank_ok(np.column_stack([x[0][k], y[0][k], zt[k], zero, zero, zero]),
                    np.column_stack([x[1][k], y[1][k], vz[k], zero, zero, zero]))


def crank_ok(poses: np.ndarray, rates: np.ndarray) -> bool:
    """Every pose in the IK's reach and its crank rates (the IK's central difference along the pose rate, EPS
    s each way: two solves, not the Jacobian's twelve) within CRANK_SHARE of the host's cap (the heave's, the
    slide's and the tilt's together; the drives' catch-up kept), read at MAX_JAC samples at most: evenly
    spread, and the fastest. (n, 6) poses and their rates (mm, deg; /s)."""
    n = len(poses)
    if not n:
        return True
    idx = np.unique(np.r_[np.linspace(0, n - 1, min(n, MAX_JAC)).round().astype(int),
                          np.argmax(np.linalg.norm(rates, axis=1))])
    cap, J = CRANK_SHARE * crank_rate(RPM_MAX), ik()
    for i in idx:
        try:
            dq = (J.solve(poses[i] + EPS * rates[i]) - J.solve(poses[i] - EPS * rates[i])) / (2 * EPS)
        except ValueError:
            return False
        if np.abs(dq).max() > cap:
            return False
    return True


def slide(xs: Path, ys: Path, t_in: float, goal, t_end: float, z: Path) -> tuple[Path, Path, float]:
    """(x path, y path, share): from the slide in force cut at t_in to rest at the largest share of the
    way to `goal` (pose x, y) that it reaches by t_end within the checks (_ok); share 0 holds where the
    cut ends at rest; when none fits, the cut brakes to rest at ~A_LAT/2 (never on at its speed, which runs
    out of the workspace; catching/intercept.py's heave band includes where it stops)."""
    x0, y0 = path_until(xs, t_in), path_until(ys, t_in)
    sx, sy = x0.state[0], y0.state[0]
    far = math.hypot(*goal)  # the goal pulled inside the reach where the plate will stand (its heave z then)
    if far > 1e-9:
        edge = float(reach(z.at(t_end), math.degrees(math.atan2(goal[1], goal[0]))))
        goal = np.asarray(goal, float) * min(1.0, edge / far)
    tries = 0
    for share in (1.0, 0.75, 0.5, 0.25, 0.0):
        gx, gy = sx + share * (goal[0] - sx), sy + share * (goal[1] - sy)
        d = math.hypot(gx - sx, gy - sy) + math.hypot(x0.state[1], y0.state[1]) * 0.1
        T = max(math.sqrt(5.8 * d / A_LAT), 0.02)
        while t_in + T <= t_end and tries < MAX_TRIES:
            tries += 1
            nx, ny = path_until(xs, t_in).to(t_in + T, (gx, 0, 0)), path_until(ys, t_in).to(t_in + T, (gy, 0, 0))
            if _ok(nx, ny, t_in, t_in + T, z):
                return nx, ny, share
            T *= 1.15
    T = max(3.0 * math.hypot(x0.state[1], y0.state[1]) / A_LAT, 0.02)  # peak deceleration ~A_LAT/2: it stops
    return _stop(path_until(xs, t_in), t_in + T), _stop(path_until(ys, t_in), t_in + T), 0.0  # 1.5 v²/A_LAT on


def _stop(p: Path, t1: float) -> Path:
    s, v, _ = p.state
    return p.to(t1, (s + v * (t1 - p.t) / 2, 0.0, 0.0))
