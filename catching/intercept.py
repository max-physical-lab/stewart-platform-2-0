"""The intercept: the level plate slides under where the ball will meet it (docs/catching-frontier.md).

The slide itself (where the ball meets a height, the reach, the band, the quintics) is
catching/slide.py, shared with any mode that meets a ball at a point (Return).

InterceptCatch is Catch (host/catch.py) with the slide: replanned with each heave plan while the
first contact is far enough, held from it on; at the hand-off the base is where the plate is
(x, y, the dock's z) and glides home sideways and up at once (Catch's glide: its tilt cap grows
back to Balance's own as the base nears home).
"""

from __future__ import annotations

import math
import time
from contextlib import contextmanager

import numpy as np

from host.catch import Catch

from . import oracle, plan
from .coheave import Depth
from .coslide import aim_deg, pull, pull_room
from .plan import flight
from .slide import FREE, GUARD, band, contact_xy, reach, slide
from .traj import Path

HELD_N = 6  # frames (50 ms) that show a held ball: sideways within HELD_MM, not falling faster than HELD_VZ
HELD_MM, HELD_VZ = 1.5, 250.0  # (a let-go ball falls 490 mm/s after 50 ms; depth noise ~5 mm at 0.5 m)
A_GLIDE = 500.0  # mm/s²: the glide home's sideways acceleration at most (its feedforward tilt ≤ 2.9°)
J_GLIDE = 10000.0  # mm/s³: and its jerk (the tilt's rate ≤ 58°/s)
ALONG = 0.01  # s between the slide's points a band must cover
HELD_UP = 20.0  # mm above the plate at least: a ball sitting on it (still, too) is Catch's to hand off


@contextmanager
def heave_in(zb):
    """Catch's planners (catching/oracle.py, plan.py) plan their heave within zb meanwhile (None: as they are).
    Their z_range is module state: the host's planning is one thread, and a swap inside a swap is refused."""
    if zb is None:
        yield
        return
    if _SWAP[0]:
        raise RuntimeError("heave_in inside heave_in: the planners' z_range is already swapped")
    keep, _SWAP[0] = (oracle.z_range, plan.z_range), True
    oracle.z_range = plan.z_range = lambda: zb
    try:
        yield
    finally:
        (oracle.z_range, plan.z_range), _SWAP[0] = keep, False


_SWAP = [False]


class InterceptCatch(Depth, Catch):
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
        self.zb: tuple | None = None  # the heave's band in force (catching/slide.py band)

    def _slide_paths(self) -> tuple[Path | None, Path | None]:
        """The slide that will be in force: a pending one's, else the current."""
        return (self.slid[1], self.slid[2]) if self.slid else (self.xs, self.ys)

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
            a = np.array([self.glide_xy[0].at(s, 2), self.glide_xy[1].at(s, 2)]) / 9810.0 * self._ff_scale(s)
            pose[4] += math.degrees(math.asin(np.clip(a[0], -0.2, 0.2)))
            pose[3] -= math.degrees(math.asin(np.clip(a[1], -0.2, 0.2)))
        return pose

    def _ff_scale(self, s: float) -> float:
        """The glide's feedforward tilt at s as a share of a/g (1; catching/glidecert.py keeps it within the table)."""
        return 1.0

    def _plan(self, now: float) -> None:
        """_replan, timed whole: Catch's own entry in stats["plan_s"] is replaced by the slide's and band's too."""
        n0, t0 = len(self.stats["plan_s"]), time.perf_counter()
        try:
            self._replan(now)
        finally:
            while len(self.stats["plan_s"]) > n0:
                self.stats["plan_s"].pop()
            self.stats["plan_s"].append(time.perf_counter() - t0)

    def _replan(self, now: float) -> None:
        """Catch's heave replan inside the z band where the plate may stand all along the slide in force and
        over the ball's contact (as far toward it as some band around the plate's z allows), then the slide.
        No such band (or no estimate): the band in force stays, and so does its slide (it was checked in it);
        a band found is the one in force from then on."""
        before, s = self.pending, self.spec
        cut = now + s.plan_delay + s.lag
        heave = self.pending[1] if self.pending else self.path
        assert heave is not None
        z0 = heave.at(cut)
        est: dict = self.flight.at(now) if self.flight.x is not None else {"ok": False}
        if not est["ok"]:
            return self._banded(now, self.zb)
        t, b, vb = flight(est["pos"][2] - self.r - self.z_off, est["vel"][2], self.ball, now)
        below = np.flatnonzero(b <= z0)
        goal = contact_xy(est, float(t[below[0]] if below.size else t[-1])) - self.home_xy
        far = math.hypot(*goal)  # (the contact's distance from home: past the clamp below, the plate does not stand under it)
        az = math.degrees(math.atan2(goal[1], goal[0]))
        along = self._along(cut)
        d = min(math.hypot(*goal), float(reach(z0, az)))
        zb = None
        while d >= 0 and (zb := band(z0, *along, (d, az))) is None:
            d -= 5.0
        if zb is None:
            return self._banded(now, self.zb)
        self.zb, self.goal = zb, goal * (d / max(far, 1e-9))
        pre = self._snap()
        self._banded(now, zb)  # (steer's tilt, planned inside, reads the slide in force or pending: the previous replan's. Its lift n·c and its
        # carry are off by the slide's change until the slide below takes over, ≤ 5.6 mm of lift. The order cannot be swapped: the slide is
        # cut to the heave plan this call makes, `path` and the first event below)
        if s.depth:  # the plan again in a shallower band where its first contact's tilt is short of the cap (catching/coheave.py)
            self._deepen(now, zb, before, pre, est, t, vb, far, d)
        if self.pending is None or self.pending is before:  # nothing new planned
            return
        t_in, path, events = self.pending
        first = next((e for e in events if e["t"] > t_in), None)  # (none: still replanned, to the band's goal: a slide
        cut = t_in + self.spec.lag  # left on toward an older, farther one leaves the heave's band, past the IK's reach)
        if self.xs is None:
            self.xs = Path(float(self.base[0]), cut - 1e-3).cruise(cut)
            self.ys = Path(float(self.base[1]), cut - 1e-3).cruise(cut)
        xs, ys = self._slide_paths()
        assert xs is not None and ys is not None
        goal = self.goal
        room = min(self.spec.pull_max, pull_room(far, d, self.r))  # (a contact past the clamp: κ within the plate's rim; ≤ 0 none)
        if first is not None and room > 0.0:  # the plate toward home from the contact where the table gives the tilt (coslide.py)
            need = self.spec.pull_need
            if need < 0.0:  # the tilt the first contact's aim asks, within the table's 8° (steer's law, catching/coslide.py)
                tc = first["t"]
                need = aim_deg(contact_xy(est, tc) - self.home_xy, est["vel"][:2], float(path.at(tc, 1) - np.interp(tc, t, vb)), self.ball.restitution,
                               float(path.at(tc, 1)))
            goal = pull(goal, float(path.at(first["t"])), room, need, self._pull_cap())
        nx, ny, _ = slide(xs, ys, cut, goal, first["t"] - GUARD if first else cut + FREE, path)
        self.slid = (t_in, nx, ny)

    def _pull_cap(self):
        """The cap the pull-in reads (catching/coslide.py pull): None, g; FilteredCatch's shield when the spec asks."""
        return None

    def _along(self, cut: float) -> list[tuple[float, float]]:
        """(r, az) every ALONG s of the slide in force from cut to its end: where the plate will stand."""
        xs, ys = self._slide_paths()
        if xs is None or ys is None:
            x, y = float(self.base[0]), float(self.base[1])
            return [(math.hypot(x, y), math.degrees(math.atan2(y, x)))]
        ts = np.append(np.arange(cut, max(xs.t, ys.t, cut), ALONG), max(xs.t, ys.t, cut))
        return [(math.hypot(xs.at(u), ys.at(u)), math.degrees(math.atan2(ys.at(u), xs.at(u)))) for u in ts]

    def _banded(self, now: float, zb) -> None:
        """Catch's own replan with its heave in zb (None: Catch's whole range, before any band)."""
        with heave_in(zb):  # the heave plan stays where the slide is possible
            super()._plan(now)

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
                tt = ts - ts.mean()
                vz = float(tt @ (ps[:, 2] - ps[:, 2].mean()) / (tt @ tt))  # the least-squares slope (polyfit's, closed)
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
        """The glide home from where the plate is: sideways and up at once, over the longest of the two at
        Catch's glide speed and the sideways quintic's bounds on its feedforward tilt (5.77·d/T² ≤ A_GLIDE,
        60·d/T³ ≤ J_GLIDE: a 6 mm glide in 76 ms swung it ±10° at 2000°/s). Balance's first pose is blended in
        (host/catch.py BLEND), not a step."""
        x, y = self._xy(t)
        super()._hand_off(t, host, est)
        self.blend = (t, host.setpoint.copy())
        assert self.glide is not None
        z, home = self.glide.segs[0].c[0], self.base
        side = math.hypot(home[0] - x, home[1] - y)
        t1 = t + max(1.875 * max(abs(home[2] - z), side) / self.spec.glide, math.sqrt(5.77 * side / A_GLIDE),
                     (60 * side / J_GLIDE) ** (1 / 3), 0.05)
        self.glide = Path(z, t).to(t1, (float(home[2]), 0, 0))
        self.glide_xy = Path(x, t).to(t1, (float(home[0]), 0, 0)), Path(y, t).to(t1, (float(home[1]), 0, 0))
        self.xs = self.ys = self.slid = self.zb = None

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
        self.zb = None
        self.recent, self.aimed = [], None
