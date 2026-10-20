"""Return's κ learning (returning/restitution.py on the live flight): the frames around each contact the
filter sees, measured SPAN s after it (or when the next flight starts), the planner's law and σ_e updated;
a flight's first contact also measures the plate's level error (host/level.py, `spec.level`).
A mixin of host/returner.py Return (its flight, paths, strikes, planner, kappa)."""

from __future__ import annotations

from collections import deque
from dataclasses import replace

import numpy as np

from balance.ball import Ball
from catching.oracle import WINDOW
from returning.limits import tilt_n
from returning.plan import Planner, Strike
from returning.restitution import Restitution
from returning.restitution import SPAN
from returning.solve import SIGMAS

from .flight import Flight
from .level import Level
from .returnbits import ReturnSpec, _pose


class Learner:
    frames: deque
    contacts: list
    kappa: Restitution
    flight: Flight
    planner: Planner
    paths: tuple | None
    strike: Strike | None
    past: deque
    b_flight: int | None
    b_seen: int
    level: Level | None
    ball: Ball
    z_b: float
    spec: ReturnSpec

    def _learn(self, f, R, reset: bool, host=None) -> None:
        """The frame's point into the contacts' window; a contact SPAN s old (or the flight's last ones, when the
        filter starts a new flight: no more frames will come for them) measured and learned from. A contact is
        the filter's bounce count past the last frame's (`b_seen`, per flight): an external camera's views move
        the filter between frames (host/extfeed.py), its bounces too."""
        if reset:  # a new flight: the last one's contacts get what frames it had, the ball maybe changed
            self._contacts(np.inf)
            self.frames.clear()
            self.kappa.new_throw()
            if self.level is not None:
                self.level.new_throw()
        if self.flight.resets != self.b_flight:  # (a flight forgotten in pose() too: Flight.reset zeroes its count)
            self.b_flight, self.b_seen = self.flight.resets, 0
        b0, self.b_seen = self.b_seen, self.flight.bounces
        if self.level is None and self.spec.level and host is not None:  # the host's (kept across modes and Returns)
            host.level = host.level or Level(host.ik)
            self.level = host.level
        if f.d_px is None or not f.d_px > 0:
            return
        self.frames.append((f.t, *self.flight.measure(f.px, f.d_px, R)))
        if self.flight.bounces > b0:
            # (b0: the flight's contacts before it, Flight.reset zeroes them; the plan and trim as they are now)
            self.contacts.append((f.t, b0, self.paths, None if host is None or host.trim is None
                                  else host.trim - (0.0 if host.cal is None else host.cal)))  # (the level's: on top of cal)
        self._contacts(f.t)

    def _contacts(self, now: float) -> None:
        while self.contacts and now > self.contacts[0][0] + SPAN:
            t_b, nth, paths, trim = self.contacts.pop(0)
            if not self.frames:
                continue
            t, z, C = zip(*self.frames)
            law0 = self.planner.law  # (the level's prediction: κ before this contact's own update)
            m = self.kappa.observe(t, z, C, t_b, self._plate)
            if m is None:
                continue
            self.planner.law = self.kappa.law()
            self.planner.sig = replace(SIGMAS, e=self.kappa.sd)
            if self.level is not None and nth == 0 and paths is not None:  # (spin 0: the flight's first contact)
                a, b, s = paths
                tc = m["t"]
                pose = _pose(self.z_b, a.at(tc), b.at(tc), s.at(tc))
                self.level.observe(m, pose, s.at(tc, 1), law0, self.ball, trim)

    def _plate(self, t: float) -> tuple[np.ndarray, float, str]:
        """The plate at t as planned: normal, speed along it, and the contact's kind (a strike's window or not)."""
        if self.paths is None:
            return np.array([0.0, 0.0, 1.0]), 0.0, "passive"
        a, b, s = self.paths
        st = [x for x in (self.strike, self.past[-1] if self.past else None) if x is not None]
        kind = "strike" if any(abs(t - x.t_c) <= WINDOW for x in st) else "passive"
        return tilt_n(a.at(t), b.at(t)), s.at(t, 1), kind
