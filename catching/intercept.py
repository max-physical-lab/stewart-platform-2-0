"""The intercept: the level plate slides under where the ball will meet it (docs/catching.md §8).

Shared with any mode that meets a ball at a point (Catch; Return): `contact_xy` predicts where the
ball's flight crosses a height, `reach` is how far the level plate may slide there (the certified
rays of motion_space.json home.lateral, catching/lateral.py), `slide` plans the sideways quintics
(pose x, y) that arrive there at rest before the contact, within the reach at every height the
heave plan passes and within A_LAT sideways and, with the heave, CRANK_SHARE of the cranks' rate cap.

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

from . import oracle, plan
from host.machine import RPM_MAX

from .machine import SPEED_SHARE, assets, crank_rate, ik, z_range
from .oracle import path_until
from .plan import flight
from .traj import Path

A_LAT = 15000.0  # mm/s²: sideways planned acceleration (the heave plans 30 000 along z at the same time)
CRANK_SHARE = SPEED_SHARE  # of the host's crank-rate cap for the heave and the slide together (the planners' share)
JAC_EVERY = 5  # samples (DT) between the crank-rate checks
MARGIN = 3.0  # mm inside the certified rays: the polygon between them is interpolated (module doc)
STOPS = 6  # braking times tried, each 1.3× the last
GUARD = 0.03  # s: the slide ends this long before the first contact (an estimate's 3σ of t)
HELD_N = 6  # frames (50 ms) that show a held ball: sideways within HELD_MM, not falling faster than HELD_VZ
HELD_MM, HELD_VZ = 1.5, 250.0  # (a let-go ball falls 490 mm/s after 50 ms; depth noise ~5 mm at 0.5 m)
HELD_UP = 20.0  # mm above the plate at least: a ball sitting on it (still, too) is Catch's to hand off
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
    moving = np.hypot(x[1], y[1]) > 1e-6
    k = np.flatnonzero(moving)[::JAC_EVERY]
    if not k.size:
        return True
    cap = CRANK_SHARE * crank_rate(RPM_MAX)  # the heave's and the slide's together (the drives' catch-up kept)
    J, kin = ik(), np.zeros(6)
    for i in np.unique(np.append(k, np.argmax(np.hypot(x[1], y[1])))):
        try:
            Ji = J.jacobian(np.array([x[0][i], y[0][i], zt[i], 0, 0, 0]))
        except ValueError:
            return False
        kin[:3] = x[1][i], y[1][i], vz[i]
        if np.abs(Ji @ kin).max() > cap:
            return False
    return True


def slide(xs: Path, ys: Path, t_in: float, goal, t_end: float, z: Path) -> tuple[Path, Path, float]:
    """(x path, y path, share): from the slide in force cut at t_in to rest at the largest share of the
    way to `goal` (pose x, y) that it reaches by t_end within the checks (_ok); share 0 holds where the
    cut ends at rest; when none fits, the cut brakes to rest (the gentlest of STOPS that passes, else the
    last: never on at its speed, which runs out of the workspace)."""
    x0, y0 = path_until(xs, t_in), path_until(ys, t_in)
    sx, sy = x0.state[0], y0.state[0]
    far = math.hypot(*goal)  # the goal pulled inside the reach where the plate will stand (its heave z then)
    if far > 1e-9:
        edge = float(reach(z.at(t_end), math.degrees(math.atan2(goal[1], goal[0]))))
        goal = np.asarray(goal, float) * min(1.0, edge / far)
    for share in (1.0, 0.75, 0.5, 0.25, 0.0):
        gx, gy = sx + share * (goal[0] - sx), sy + share * (goal[1] - sy)
        d = math.hypot(gx - sx, gy - sy) + math.hypot(x0.state[1], y0.state[1]) * 0.1
        T = max(math.sqrt(5.8 * d / A_LAT), 0.02)
        while t_in + T <= t_end:
            nx, ny = path_until(xs, t_in).to(t_in + T, (gx, 0, 0)), path_until(ys, t_in).to(t_in + T, (gy, 0, 0))
            if _ok(nx, ny, t_in, t_in + T, z):
                return nx, ny, share
            T *= 1.15
    T = max(3.0 * math.hypot(x0.state[1], y0.state[1]) / A_LAT, 0.02)  # peak deceleration ~A_LAT/2
    for _ in range(STOPS):
        nx, ny = (_stop(path_until(p, t_in), t_in + T) for p in (xs, ys))
        if _ok(nx, ny, t_in, t_in + T, z):
            break
        T *= 1.3
    return nx, ny, 0.0


def _stop(p: Path, t1: float) -> Path:
    s, v, _ = p.state
    return p.to(t1, (s + v * (t1 - p.t) / 2, 0.0, 0.0))


class InterceptCatch(Catch):
    """Catch with the sideways slide under the ball (module doc)."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.home_xy = np.asarray(self.cam.center[:2], float)  # world x, y of the plate center at pose x, y 0
        self.xs: Path | None = None
        self.ys: Path | None = None
        self.glide_xy: tuple[Path, Path] | None = None  # (x path, y path) of the base home after the hand-off
        self.slid: tuple[float, Path, Path] | None = None  # (t in force, x path, y path) waiting for its heave plan
        self.recent: list = []  # (t, world point) of the last HELD_N sightings
        self.aimed = None  # world x, y of a held ball the plate went under
        self.dipped = False  # the ball was within HELD_UP of the plate since the last re-arm
        self.share: list[float] = []  # each slide's share of the way to the predicted contact

    def _xy(self, t: float) -> tuple[float, float]:
        if self.xs is None or self.ys is None:
            return float(self.base[0]), float(self.base[1])
        return self.xs.at(t), self.ys.at(t)

    def pose(self, t: float, host) -> np.ndarray:
        if self.slid and t >= self.slid[0]:  # its heave plan takes over now (Catch.pose)
            _, self.xs, self.ys = self.slid
            self.slid = None
        pose = super().pose(t, host)
        if self.handed is None and self.approach is None:
            pose[0], pose[1] = self._xy(t + self.spec.lag)
        elif self.handed is not None and self.glide_xy is not None:  # carried home: gravity along the plate's
            # acceleration keeps the ball where it sits (catching/authority.py: else it shifts −L/(1+k))
            s = t + self.spec.lag
            a = np.array([self.glide_xy[0].at(s, 2), self.glide_xy[1].at(s, 2)]) / 9810.0
            pose[4] += math.degrees(math.asin(np.clip(a[0], -0.2, 0.2)))
            pose[3] -= math.degrees(math.asin(np.clip(a[1], -0.2, 0.2)))
        return pose

    def _plan(self, now: float) -> None:
        """Catch's heave replan inside the z band where the plate may stand both where it is and over the
        ball's contact (as far toward it as some band around the plate's z allows), then the slide."""
        before, s = self.pending, self.spec
        cut = now + s.plan_delay + s.lag
        heave = self.pending[1] if self.pending else self.path
        xs, ys = (self.slid[1], self.slid[2]) if self.slid else (self.xs, self.ys)
        x0, y0 = (xs.at(cut), ys.at(cut)) if xs is not None and ys is not None else (float(self.base[0]), float(self.base[1]))
        assert heave is not None
        z0 = heave.at(cut)
        est: dict = self.flight.at(now) if self.flight.x is not None else {"ok": False}
        if not est["ok"]:
            return super()._plan(now)
        t, b, _ = flight(est["pos"][2] - self.r - self.z_off, est["vel"][2], self.ball, now)
        below = np.flatnonzero(b <= z0)
        goal = contact_xy(est, float(t[below[0]] if below.size else t[-1])) - self.home_xy
        az = math.degrees(math.atan2(goal[1], goal[0]))
        here = (math.hypot(x0, y0), math.degrees(math.atan2(y0, x0)))
        d = min(math.hypot(*goal), float(reach(z0, az)))
        zb = None
        while d >= 0 and (zb := band(z0, here, (d, az))) is None:
            d -= 5.0
        if zb is None:  # not even where it is (a rebuilt table): Catch's own range
            return super()._plan(now)
        self.goal = goal * (d / max(math.hypot(*goal), 1e-9))
        keep = oracle.z_range, plan.z_range
        oracle.z_range = plan.z_range = lambda: zb  # the heave plan stays where the slide is possible
        try:
            super()._plan(now)
        finally:
            oracle.z_range, plan.z_range = keep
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
        assert xs is not None and ys is not None
        nx, ny, share = slide(xs, ys, cut, self.goal, first["t"] - GUARD, path)
        self.slid, self.share = (t_in, nx, ny), self.share + [share]

    def frame(self, f, host) -> None:
        """A held ball (still in view: a hand, a holder) is not a flight: the plate slides under it at
        the wait height (within the reach there) and the flight starts when it is let go. A ball that has
        been down at the plate since the re-arm is in play, not held (a low bounce's apex looks still)."""
        if self.handed is None and self.approach is None and self.path is not None and f.px is not None \
                and f.d_px and f.d_px > 0:
            R, _ = host.belief(f.t)
            self.recent = (self.recent + [(f.t, self.cam.point(f.px, f.d_px, self.r, R))])[-HELD_N:]
            if len(self.recent) == HELD_N:
                ts, ps = np.array([s for s, _ in self.recent]), np.array([q for _, q in self.recent])
                spread = np.hypot(*(ps[:, :2] - ps[:, :2].mean(0)).T).max()
                vz = np.polyfit(ts - ts[0], ps[:, 2], 1)[0]
                up = ps[:, 2] - self.r - self._surface(host.t)[0]
                self.dipped |= bool(up[-1] <= HELD_UP)
                if spread < HELD_MM and vz > -HELD_VZ and not self.dipped and not self.low and self.pending is None \
                        and self._resting(host.t):
                    self.flight.reset()
                    self._aim(max(f.ready, host.t), ps[:, :2].mean(0))
                    return
        super().frame(f, host)

    def _aim(self, now: float, xy) -> None:
        """Under the held ball: the slide toward it at the wait height, within the band there."""
        if self.aimed is not None and np.hypot(*(self.aimed - xy)) < 2.0:
            return
        cut = now + self.spec.lag
        assert self.path is not None
        z0, goal = self.path.at(cut), np.asarray(xy, float) - self.home_xy
        az = math.degrees(math.atan2(goal[1], goal[0]))
        d = min(math.hypot(*goal), float(reach(z0, az)))
        if self.xs is None:
            self.xs = Path(float(self.base[0]), cut - 1e-3).cruise(cut)
            self.ys = Path(float(self.base[1]), cut - 1e-3).cruise(cut)
        far = max(math.hypot(*goal), 1e-9)
        assert self.xs is not None and self.ys is not None
        nx, ny, _ = slide(self.xs, self.ys, cut, goal * (d / far), cut + 1.0, Path(z0, cut).cruise(cut + 1.0))
        self.xs, self.ys, self.aimed = nx, ny, np.asarray(xy, float)

    def _hand_off(self, t: float, host, est: dict) -> None:
        """The glide home from where the plate is: sideways and up at once, over the longer of the two
        (Catch's glide speed)."""
        x, y = self._xy(t)
        super()._hand_off(t, host, est)
        assert self.glide is not None
        z, home = self.glide.segs[0].c[0], self.base
        far = max(abs(home[2] - z), math.hypot(home[0] - x, home[1] - y))
        t1 = t + max(1.875 * far / self.spec.glide, 0.05)
        self.glide = Path(z, t).to(t1, (float(home[2]), 0, 0))
        self.glide_xy = Path(x, t).to(t1, (float(home[0]), 0, 0)), Path(y, t).to(t1, (float(home[1]), 0, 0))
        self.xs = self.ys = self.slid = None

    def _glided(self, t: float) -> np.ndarray:
        base = super()._glided(t)
        if self.glide_xy is not None:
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
        self.glide_xy = None
        self.dipped = False
        self.recent, self.aimed = [], None
