"""The intercept: the level plate slides under where the ball will meet it (docs/catching.md §8).

Shared with any mode that meets a ball at a point (Catch; Return): `contact_xy` predicts where the
ball's flight crosses a height, `reach` is how far the level plate may slide there (the certified
rays of motion_space.json home.lateral, catching/lateral.py), `slide` plans the sideways quintics
(pose x, y) that arrive there at rest before the contact, within the reach at every height the
heave plan passes and within the sideways caps (A_LAT, V_SHARE of the drives' speed sideways).

InterceptCatch is Catch (host/catch.py) with the slide: replanned with each heave plan while the
first contact is far enough, held from it on; at the hand-off the base is where the plate is
(x, y, the dock's z) and glides home sideways and up at once (Catch's glide: its tilt cap grows
back to Balance's own as the base nears home).
"""

from __future__ import annotations

import math
from functools import lru_cache

import numpy as np

from host.catch import Catch

from .machine import assets, speed_cap
from .oracle import path_until
from .traj import Path

A_LAT = 15000.0  # mm/s²: sideways planned acceleration (the heave plans 30 000 along z at the same time)
V_SHARE = 0.5  # of the drives' sideways speed cap at the pose (the rest is the heave's)
MARGIN = 3.0  # mm inside the certified rays: the polygon between them is interpolated (module doc)
GUARD = 0.03  # s: the slide ends this long before the first contact (an estimate's 3σ of t)
DT = 2e-3  # s between the samples a slide is checked at


@lru_cache(maxsize=1)
def _table() -> tuple[np.ndarray, np.ndarray, np.ndarray]:
    lat = assets()[1]["home"].get("lateral")
    if lat is None:
        raise RuntimeError("motion_space.json has no home.lateral: run `uv run python -m catching.lateral` "
                           "(npm run space's step)")
    return np.asarray(lat["z"]), np.asarray(lat["az"]), np.asarray(lat["r"])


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


def contact_xy(est: dict, t_c: float) -> np.ndarray:
    """The ball's world x, y (mm) at time t_c on its estimated flight (drag over the fall is a small
    share of the sideways speed: a straight line)."""
    return est["pos"][:2] + est["vel"][:2] * (t_c - est["t"])


def _ok(xs: Path, ys: Path, t0: float, t1: float, z: Path) -> bool:
    t, x = xs.span(t0, DT)
    _, y = ys.span(t0, DT)
    tz, zz = z.span(t0, DT) if z.t > t0 else (np.array([t0]), np.array([[z.at(t0)]]))
    zt = np.interp(t, tz, zz[0])  # (a heave plan ends at rest: its last z after)
    r, az = np.hypot(x[0], y[0]), np.degrees(np.arctan2(y[0], x[0]))
    if (r > reach(zt, az) + 1e-9).any() or (np.hypot(x[2], y[2]) > 1.01 * A_LAT).any():
        return False
    v = np.hypot(x[1], y[1])
    k = int(np.argmax(v))
    if v[k] < 1e-6:
        return True
    try:
        cap = speed_cap([x[0][k], y[0][k], zt[k], 0, 0, 0], [x[1][k] / v[k], y[1][k] / v[k], 0, 0, 0, 0])
    except ValueError:
        return False
    return v[k] <= V_SHARE * cap


def slide(xs: Path, ys: Path, t_in: float, goal, t_end: float, z: Path) -> tuple[Path, Path, float]:
    """(x path, y path, share): from the slide in force cut at t_in to rest at the largest share of the
    way to `goal` (pose x, y) that it reaches by t_end within the checks (_ok); share 0 holds where the
    cut ends at rest (a moving cut that cannot stop in time keeps its own way)."""
    x0, y0 = path_until(xs, t_in), path_until(ys, t_in)
    sx, sy = x0.state[0], y0.state[0]
    far = math.hypot(*goal)  # the goal pulled inside the reach where the plate will stand (its heave z then)
    if far > 1e-9:
        edge = float(reach(z.at(t_end), math.degrees(math.atan2(goal[1], goal[0]))))
        goal = np.asarray(goal, float) * min(1.0, edge / far)
    best = None
    for share in (1.0, 0.75, 0.5, 0.25, 0.0):
        gx, gy = sx + share * (goal[0] - sx), sy + share * (goal[1] - sy)
        d = math.hypot(gx - sx, gy - sy) + math.hypot(x0.state[1], y0.state[1]) * 0.1
        T = max(math.sqrt(5.8 * d / A_LAT), 0.02)
        while t_in + T <= t_end:
            nx, ny = path_until(xs, t_in).to(t_in + T, (gx, 0, 0)), path_until(ys, t_in).to(t_in + T, (gy, 0, 0))
            if _ok(nx, ny, t_in, t_in + T, z):
                return nx, ny, share
            T *= 1.15
        if share == 0.0:
            best = (x0.cruise(t_in + 1e-3), y0.cruise(t_in + 1e-3), 0.0)
    return best


class InterceptCatch(Catch):
    """Catch with the sideways slide under the ball (module doc)."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.home_xy = np.asarray(self.cam.center[:2], float)  # world x, y of the plate center at pose x, y 0
        self.xs = self.ys = None
        self.slid = None  # (t in force, x path, y path) waiting for its heave plan
        self.share: list[float] = []  # each slide's share of the way to the predicted contact

    def _xy(self, t: float) -> tuple[float, float]:
        if self.xs is None:
            return float(self.base[0]), float(self.base[1])
        return self.xs.at(t), self.ys.at(t)

    def pose(self, t: float, host) -> np.ndarray:
        if self.slid and t >= self.slid[0]:  # its heave plan takes over now (Catch.pose)
            _, self.xs, self.ys = self.slid
            self.slid = None
        pose = super().pose(t, host)
        if self.handed is None and self.approach is None:
            pose[0], pose[1] = self._xy(t + self.spec.lag)
        return pose

    def _plan(self, now: float) -> None:
        before = self.pending
        super()._plan(now)
        if self.pending is None or self.pending is before:  # nothing new planned
            return
        t_in, path, events = self.pending
        first = next((e for e in events if e["t"] > t_in), None)
        if first is None:
            return
        cut = t_in + self.spec.lag
        if self.xs is None:
            self.xs = Path(float(self.base[0]), cut - 1e-3).cruise(cut)
            self.ys = Path(float(self.base[1]), cut - 1e-3).cruise(cut)
        xs, ys = (self.slid[1], self.slid[2]) if self.slid else (self.xs, self.ys)
        goal = contact_xy(self.flight.at(now), first["t"]) - self.home_xy
        nx, ny, share = slide(xs, ys, cut, goal, first["t"] - GUARD, path)
        self.slid, self.share = (t_in, nx, ny), self.share + [share]

    def _hand_off(self, t: float, host, est: dict) -> None:
        """The glide home from where the plate is: sideways and up at once, over the longer of the two
        (Catch's glide speed)."""
        x, y = self._xy(t)
        super()._hand_off(t, host, est)
        z, home = self.glide.segs[0].c[0], self.base
        far = max(abs(home[2] - z), math.hypot(home[0] - x, home[1] - y))
        t1 = t + max(1.875 * far / self.spec.glide, 0.05)
        self.glide = Path(z, t).to(t1, (float(home[2]), 0, 0))
        self.glide_xy = Path(x, t).to(t1, (float(home[0]), 0, 0)), Path(y, t).to(t1, (float(home[1]), 0, 0))
        self.xs = self.ys = self.slid = None

    def _glided(self, t: float) -> np.ndarray:
        base = super()._glided(t)
        base[0], base[1] = self.glide_xy[0].at(t), self.glide_xy[1].at(t)
        return base

    def _rearm(self, t: float, z: float) -> None:
        """Back to the wait pose: sideways home over the rise too."""
        x, y = self._xy(t)
        super()._rearm(t, z)
        t1 = t + self.spec.rise
        self.xs = Path(x, t).to(t1, (float(self.base[0]), 0, 0))
        self.ys = Path(y, t).to(t1, (float(self.base[1]), 0, 0))
        self.slid = None
