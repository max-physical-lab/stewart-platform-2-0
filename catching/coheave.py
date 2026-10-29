"""The heave's depth co-planned with the steer's tilt (docs/catching-frontier.md §4, "heave depth").

The tilt the table certifies falls with depth: at the centre line the shield's cap is 8° from z ≈ +12 mm and 0.36°/mm (drive_ratio) less
below it (4.7° at +5, 3.1° at −3), and a touch's plate keeps descending at u through the tilt's hold and brakes 0.75·u²/A_PLAN deeper.
InterceptCatch._replan plans the heave in the band as it was (the earliest feasible contact: its depth is the ball's, a late plan meets it
low). `_room` reads the first contact of the plan found: the tilt its aim asks (coslide.aim_deg) against the least cap the plate has
toward any push over the hold (`Depth._depth_cap`: the shield's, else the table's certified cap, never g), standing where the pull-in puts it. Short of it, `floor` is the lowest plate height from which the aim
is allowed there; `_deepen` plans again with the heave's band cut at it (a shallower brake: a slower touch, a hold, a dock) and keeps
whichever plan has the more room. `CatchSpec.depth`.
"""

from __future__ import annotations

from typing import Any

import numpy as np

from .machine import z_range
from .steeraim import HOLD
from . import tiltcap
from .tiltcap import cap_any

TOL = 0.25  # deg: need within this of the cap is allowed (the table's resolution)
STEP = 1.25  # mm between the heights tried for the floor
N_HOLD = 5  # samples of the plate's height over the hold


def hold_cap(cap, xy, path, tc: float) -> float:
    """deg: the least cap toward any push over the tilt's hold [tc, tc + HOLD], the plate at pose x, y `xy` on heave `path`."""
    ts = tc + np.linspace(0.0, HOLD, N_HOLD)
    poses = np.zeros((N_HOLD, 6))
    poses[:, :2] = xy
    poses[:, 2] = [path.at(float(s)) for s in ts]
    return float(cap(poses).min())


def room(cap, xy, path, tc: float, need: float) -> float:
    """deg: hold_cap less the aim's tilt (≤ 8°, the table's), negative short of it."""
    return hold_cap(cap, xy, path, tc) - min(need, tiltcap.NEED)


def floor(cap, xy, need: float, z_top: float) -> float | None:
    """mm: the lowest plate height z ≤ z_top from which the cap at `xy` allows the aim (need ≤ 8° within TOL), None: none up to z_top."""
    lo, hi = z_range()
    zs = np.arange(lo, min(z_top, hi) + 1e-9, STEP)
    if not zs.size:
        return None
    poses = np.zeros((len(zs), 6))
    poses[:, :2], poses[:, 2] = xy, zs
    ok = np.flatnonzero(cap(poses) >= min(need, tiltcap.NEED) - TOL)
    return float(zs[ok[0]]) if ok.size else None


class Depth:
    """InterceptCatch's depth co-planning (module doc): `_deepen`, after the heave plan of a replan."""

    pending: Any
    phase: Any
    done: Any
    stats: Any
    spec: Any
    goal: Any
    home_xy: Any
    ball: Any
    r: Any
    _pull_cap: Any
    _banded: Any
    _count: Any
    flight: Any
    _u_in: Any  # (steer's Reading only: catching/steerlearn.py)

    def _snap(self) -> tuple:
        """What Catch._plan changes (host/catch.py): the plan pending, its phase, the events done, the counters."""
        return self.pending, self.phase, self.done, {k: self.stats[k] for k in ("plans", "failed", "jumps")}

    def _restore(self, snap: tuple) -> None:
        self.pending, self.phase, self.done = snap[:3]
        self.stats.update(snap[3])

    def _need(self, est: dict, t, vb, path, tc: float) -> float:
        """deg: the tilt the contact at tc asks (the spec's fixed pull_need, else steer's aim: catching/coslide.py aim_deg)."""
        from .coslide import aim_deg
        from .slide import contact_xy

        if self.spec.pull_need >= 0.0:
            return self.spec.pull_need
        u = float(path.at(tc, 1))
        U = self._u_in((self.flight.resets, est["bounces"])) if getattr(self.spec, "aim_exact", False) and hasattr(self, "_u_in") else None
        return aim_deg(contact_xy(est, tc) - self.home_xy, est["vel"][:2], u - float(np.interp(tc, t, vb)), self.ball.restitution, u,
                       exact=None if U is None else (U, self.ball))

    def _depth_cap(self):
        """The cap the depth reads: poses (n, 6) -> deg toward any push. The table's certified cap; FilteredCatch's is its shield's (catching/filtered.py),
        which `pull_shield` off or another mode must not swap for g (`tiltcap.envelope`: up to 4.5° above it)."""
        return cap_any

    def _pulled(self, est: dict, t, vb, path, tc: float, far: float, d: float) -> tuple[np.ndarray, float]:
        """(the plate goal pulled toward home for the contact at tc, the tilt that contact asks): `_replan`'s slide and `_room` read the same."""
        from .coslide import pull, pull_room

        need, goal = self._need(est, t, vb, path, tc), self.goal
        rm = min(self.spec.pull_max, pull_room(far, d, self.r))  # (a contact past the clamp: κ within the plate's rim; ≤ 0 none)
        if rm > 0.0:
            goal = pull(goal, float(path.at(tc)), rm, need, self._pull_cap())
        return goal, need

    def _room(self, est: dict, t, vb, far: float, d: float):
        """(room deg, need deg, plate xy at the first contact, its t) of the pending plan; room inf for a dock (no tilt); None: no first event."""
        if self.pending is None:
            return None
        t_in, path, events = self.pending
        first = next((e for e in events if e["t"] > t_in), None)
        if first is None:
            return None
        if first["kind"] == "dock":
            return float("inf"), 0.0, self.goal, first["t"]
        tc = first["t"]
        goal, need = self._pulled(est, t, vb, path, tc, far, d)
        return room(self._depth_cap(), goal, path, tc, need), need, goal, tc

    def _deepen(self, now: float, zb, before, pre: tuple, est: dict, t, vb, far: float, d: float) -> None:
        """The heave plan just made (pending; `pre` the state before it): if its first contact's tilt is short of the cap over the hold, plan
        again inside the band cut at the floor from which the aim is allowed, and keep that plan if it has more room than this one by TOL."""
        if self.pending is None or self.pending is before:
            return
        cur = self._room(est, t, vb, far, d)
        if cur is None or cur[0] >= -TOL:
            return
        _, need, xy, tc = cur
        fl = floor(self._depth_cap(), xy, need, zb[1])
        if fl is None or fl <= zb[0]:
            return
        post = self._snap()
        self._restore(pre)
        self._count("heave_depth_tried")
        self._banded(now, (fl, zb[1]))
        alt = self._room(est, t, vb, far, d) if self.pending is not before else None
        if alt is not None and alt[0] > cur[0] + TOL:
            self._count("heave_depth_taken")
            return
        self._restore(post)
