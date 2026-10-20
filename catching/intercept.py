"""The intercept: the level plate slides under where the ball will meet it (docs/catching.md §8).

The slide itself (where the ball meets a height, the reach, the band, the quintics) is
catching/slide.py, shared with any mode that meets a ball at a point (Return).

InterceptCatch is Catch (host/catch.py) with the slide: replanned with each heave plan while the
first contact is far enough, held from it on; at the hand-off the base is where the plate is
(x, y, the dock's z) and glides home sideways and up at once (Catch's glide: its tilt cap grows
back to Balance's own as the base nears home).
"""

from __future__ import annotations

import math

import numpy as np

from host.catch import Catch

from . import oracle, plan
from .oracle import path_until
from .plan import flight
from .slide import A_LAT, FREE, GUARD, _stop, band, contact_xy, reach, slide
from .traj import Path

HELD_N = 6  # frames (50 ms) that show a held ball: sideways within HELD_MM, not falling faster than HELD_VZ
HELD_MM, HELD_VZ = 1.5, 250.0  # (a let-go ball falls 490 mm/s after 50 ms; depth noise ~5 mm at 0.5 m)
HELD_UP = 20.0  # mm above the plate at least: a ball sitting on it (still, too) is Catch's to hand off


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
        self.depth = 0  # _next's nesting (Catch._next recurses once at the hand-off)
        self.share: list[float] = []  # each slide's share of the way to the predicted contact

    def _xy(self, t: float) -> tuple[float, float]:
        if self.xs is None or self.ys is None:
            return float(self.base[0]), float(self.base[1])
        return self.xs.at(t), self.ys.at(t)

    def _next(self, t: float, host) -> np.ndarray:
        """Catch's pose with the slide's x, y, or after the hand-off the glide's feedforward tilt: here, not in
        pose(), so a re-arm's or the hand-off's blend (host/catch.py BLEND) covers them (Catch._next recurses
        at the hand-off: only the outermost call adds them)."""
        self.depth += 1
        try:
            if self.depth == 1 and self.slid and t >= self.slid[0]:  # its heave plan takes over now
                _, self.xs, self.ys = self.slid
                self.slid = None
            pose = super()._next(t, host)
        finally:
            self.depth -= 1
        if self.depth:
            return pose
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
        """Catch's heave replan inside the z band where the plate may stand where it is, where a brake
        from now would stop it, and over the ball's contact (as far toward it as some band around the
        plate's z allows), then the slide."""
        before, s = self.pending, self.spec
        cut = now + s.plan_delay + s.lag
        heave = self.pending[1] if self.pending else self.path
        xs, ys = (self.slid[1], self.slid[2]) if self.slid else (self.xs, self.ys)
        x0, y0, vx, vy = float(self.base[0]), float(self.base[1]), 0.0, 0.0
        if xs is not None and ys is not None:
            x0, y0, vx, vy = xs.at(cut), ys.at(cut), xs.at(cut, 1), ys.at(cut, 1)
        k = 1.5 * math.hypot(vx, vy) / A_LAT  # s: where a brake from cut stops (catching/slide.py slide's fallback)
        assert heave is not None
        z0 = heave.at(cut)
        est: dict = self.flight.at(now) if self.flight.x is not None else {"ok": False}
        if not est["ok"]:
            return self._unbanded(now)
        t, b, _ = flight(est["pos"][2] - self.r - self.z_off, est["vel"][2], self.ball, now)
        below = np.flatnonzero(b <= z0)
        goal = contact_xy(est, float(t[below[0]] if below.size else t[-1])) - self.home_xy
        az = math.degrees(math.atan2(goal[1], goal[0]))
        here = (math.hypot(x0, y0), math.degrees(math.atan2(y0, x0)))
        stop = (math.hypot(x0 + vx * k, y0 + vy * k), math.degrees(math.atan2(y0 + vy * k, x0 + vx * k)))
        d = min(math.hypot(*goal), float(reach(z0, az)))
        zb = None
        while d >= 0 and (zb := band(z0, here, stop, (d, az))) is None:
            d -= 5.0
        if zb is None:  # not even where it is (a rebuilt table): Catch's own range
            return self._unbanded(now)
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
        first = next((e for e in events if e["t"] > t_in), None)  # (none: still replanned, to the band's goal: a slide
        cut = t_in + self.spec.lag  # left on toward an older, farther one leaves the heave's band, past the IK's reach)
        if self.xs is None:
            self.xs = Path(float(self.base[0]), cut - 1e-3).cruise(cut)
            self.ys = Path(float(self.base[1]), cut - 1e-3).cruise(cut)
        xs, ys = (self.slid[1], self.slid[2]) if self.slid else (self.xs, self.ys)
        assert xs is not None and ys is not None
        nx, ny, share = slide(xs, ys, cut, self.goal, first["t"] - GUARD if first else cut + FREE, path)
        self.slid, self.share = (t_in, nx, ny), self.share + [share]

    def _unbanded(self, now: float) -> None:
        """Catch's own replan (no estimate, or no band toward the goal): the slide brakes to rest from now
        on and the heave stays in the band where it stops (else z may climb where that x, y is out of reach)."""
        xs, ys = (self.slid[1], self.slid[2]) if self.slid else (self.xs, self.ys)
        if xs is None or ys is None:
            return super()._plan(now)
        cut = now + self.spec.lag
        x0, y0 = path_until(xs, cut), path_until(ys, cut)
        T = max(3.0 * math.hypot(x0.state[1], y0.state[1]) / A_LAT, 0.02)
        bx, by = _stop(x0, cut + T), _stop(y0, cut + T)
        heave = self.pending[1] if self.pending else self.path
        assert heave is not None
        end = (math.hypot(bx.state[0], by.state[0]), math.degrees(math.atan2(by.state[0], bx.state[0])))
        zb, before, keep = band(heave.at(cut), end), self.pending, (oracle.z_range, plan.z_range)
        if zb is not None:
            oracle.z_range = plan.z_range = lambda: zb
        try:
            super()._plan(now)
        finally:
            oracle.z_range, plan.z_range = keep
        if self.pending is not before:
            self.xs, self.ys, self.slid = bx, by, None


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
        self.blend = (t, host.setpoint.copy())  # Balance's first pose (its tilt) blended in, not a step (host/catch.py BLEND)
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
