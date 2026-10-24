"""Which contact catching/steer.py aims at (module doc there: EARLY, CARRY, a new plan's dock): `meets`, and the
mixin Aim's _target (the contact), _next_contact (the carry's) and _docked (a tilt aimed at a contact the new plan
no longer has, leveled)."""

from __future__ import annotations

from typing import Any

import numpy as np

from .plan import flight
from .traj import Path

HOLD = 0.01  # s past the contact
MIN_V = 300.0  # mm/s closing speed below which a contact is not steered (a dock: nothing to push with)
DT = 0.005  # s between the crank-rate checks
EARLY = True  # steer the contact the heave in force meets on frames without a new plan
EARLY_SIGMA = 400.0  # mm/s: σ_vz an early aim needs (Catch plans at 80: from 2 m that is 33 ms before the contact)
CARRY_T = 0.3  # s
CARRY_SEG = 2 * DT  # s: the carry's segment between the two holds at least (a _rates_ok sample inside it; 0: a quintic over 0 s)


def meets(path: Path, t: np.ndarray, zb: np.ndarray, t0: float) -> float | None:
    """When the ball's flight (t, its bottom zb: catching/plan.py flight) first comes down to the heave `path` after
    t0 (it holds its last state after its end: Path.at's), None: not within the flight's grid."""
    k = t >= t0
    t, zb = t[k], zb[k]
    if not t.size:
        return None
    z0, v0, t1 = path.tail()
    z = z0 + v0 * (t - t1)
    if t1 > t[0]:
        ts, zz = path.span(t[0])
        z = np.where(t <= t1, np.interp(t, ts, zz[0]), z)
    hit = np.flatnonzero(zb <= z)
    return float(t[hit[0]]) if hit.size else None


class Aim:
    """SteerCatch's contact choice (catching/steer.py SteerCatch: its state aim, tilt, pending, events, path)."""

    aim: tuple | None
    tilt: tuple | None
    pending: tuple | None
    events: list
    path: Any
    spec: Any
    flight: Any
    ball: Any
    _count: Any
    _level: Any

    def _docked(self, cut: float, heave: Path, dock: bool = True) -> None:
        """A new plan whose first event after its start is a dock (dock False: no event at all): a tilt aimed at a contact
        past `cut` is aimed at one the plan no longer has (EARLY's, or a carry's), and a dock under a tilt hands the ball
        over rolling: leveled from cut, or from the first aimed contact's hold when that contact is before cut (only the
        carry's is past it)."""
        if self.aim is None or self.tilt is None or self.aim[1] <= cut:
            return
        start = cut if self.aim[0] > cut else max(cut, self.aim[0] + HOLD)
        self._count("steer_dock_levels" if dock else "steer_eventless_levels")
        if self.aim[2] and dock:
            self._count("steer_early_leveled_for_dock")
        self._level(start, heave)

    def _target(self, est0: dict, now: float, new: bool, t: np.ndarray, zb: np.ndarray) -> tuple | None:
        """(heave, cut, contact time, EARLY) of the contact to aim at (module doc), None: none."""
        lag = self.spec.lag
        if new:  # a new heave plan: its first contact
            assert self.pending is not None
            t_in, path, events = self.pending
            first = next((e for e in events if e["t"] > t_in), None)
            if first is None or first["kind"] == "dock":
                self._docked(t_in + lag, path, first is not None)
                return None
            return path, t_in + lag, first["t"], False
        if not EARLY or est0["sigma_vz"] > EARLY_SIGMA or est0["bounces"] != self.flight.bounces:  # (not n_min: doc)
            return None
        t_in = now + self.spec.plan_delay  # none: the contact the heave in force meets
        path, events = (self.pending[1], self.pending[2]) if self.pending else (self.path, self.events)
        nxt = next((e for e in events if e["t"] > t_in), None)
        if nxt is not None and nxt["kind"] == "dock":
            self._count("steer_early_skipped_for_dock")
            return None
        if path is None or (tc := meets(path, t, zb, t_in)) is None:
            return None
        return path, t_in + lag, tc, True

    def _next_contact(self, path: Path, tc: float, zc: float, up: float) -> tuple[float, float] | None:
        """(t, closing speed) of the contact after the one at tc (the ball's bottom at zc, leaving at `up` mm/s) on the
        heave in force, if it is one to steer: soon enough that the next flight's own aim may come too late (CARRY_T),
        far enough for a segment between the two holds (CARRY_SEG), and not a dock (MIN_V); None otherwise."""
        t, zb, vb = flight(zc, up, self.ball, tc)
        t2 = meets(path, t, zb, tc + HOLD)
        if t2 is None or t2 - tc > CARRY_T or t2 - tc - HOLD < CARRY_SEG:
            return None
        v2 = path.at(t2, 1) - float(np.interp(t2, t, vb))
        return (t2, v2) if v2 >= MIN_V else None
