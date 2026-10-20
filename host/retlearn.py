"""Return's κ learning (returning/restitution.py on the live flight): the frames around each contact the
filter sees, measured SPAN s after it (or when the next flight starts), the planner's law and σ_e updated;
a flight's first contact also measures the plate's level error (host/level.py, `spec.level`).
A mixin of host/returner.py Return (its flight, paths, strikes, planner, kappa)."""

from __future__ import annotations

from collections import deque
from typing import Any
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
    level: Level | None
    ball: Ball
    host: Any
    z_b: float
    spec: ReturnSpec

    def _learn(self, f, R, b0: int, reset: bool, host=None) -> None:
        """The frame's point into the contacts' window; a contact SPAN s old (or the flight's last ones, when the
        filter starts a new flight: no more frames will come for them) measured and learned from."""
        if reset:  # a new flight: the last one's contacts get what frames it had, the ball maybe changed
            self._contacts(np.inf)
            self.frames.clear()
            self.kappa.new_throw()
            b0 = 0
        if self.level is None and self.spec.level and host is not None:
            self.level, self.host = Level(host.ik), host
        if f.d_px is None or not f.d_px > 0:
            return
        self.frames.append((f.t, *self.flight.measure(f.px, f.d_px, R)))
        if self.flight.bounces > b0:
            self.contacts.append((f.t, b0))  # (b0: the flight's contacts before it, Flight.reset zeroes them)
        self._contacts(f.t)

    def _contacts(self, now: float) -> None:
        while self.contacts and now > self.contacts[0][0] + SPAN:
            t_b, nth = self.contacts.pop(0)
            if not self.frames:
                continue
            t, z, C = zip(*self.frames)
            m = self.kappa.observe(t, z, C, t_b, self._plate)
            if m is None:
                continue
            self.planner.law = self.kappa.law()
            self.planner.sig = replace(SIGMAS, e=self.kappa.sd)
            if self.level is not None and nth == 0 and self.paths is not None:  # (spin 0: the flight's first contact)
                a, b, s = self.paths
                pose = _pose(self.z_b, a.at(m["t"]), b.at(m["t"]), s.at(m["t"]))
                self.level.observe(m, pose, self._plate(m["t"])[1], self.planner.law, self.ball, self.host.trim)

    def _plate(self, t: float) -> tuple[np.ndarray, float, str]:
        """The plate at t as planned: normal, speed along it, and the contact's kind (a strike's window or not)."""
        if self.paths is None:
            return np.array([0.0, 0.0, 1.0]), 0.0, "passive"
        a, b, s = self.paths
        st = [x for x in (self.strike, self.past[-1] if self.past else None) if x is not None]
        kind = "strike" if any(abs(t - x.t_c) <= WINDOW for x in st) else "passive"
        return tilt_n(a.at(t), b.at(t)), s.at(t, 1), kind
