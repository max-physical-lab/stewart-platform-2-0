"""Return's κ learning (returning/restitution.py on the live flight): the frames around each contact the
filter sees, measured SPAN s after it (or when the next flight starts), the planner's law and σ_e updated;
a flight's first contact also measures the plate's level error (host/level.py, `spec.level`).
A mixin of host/returner.py Return (its flight, paths, strikes, planner, kappa).

Off the tick (catching/offtick.py: Return planned in a worker) the fit (`learned`: ~2 ms, the level's ~0.5 ms) runs
in the "calls" worker (catching/offwire.py), one contact at a time in the tick's order, on copies of κ and the level;
its result is applied as the plans' are ("proc": at once, the tick's own bit for bit; "model": at the call + its
round trip), and a new flight takes any result out first (as the tick: the last flight's contacts, then new_throw)."""

from __future__ import annotations

import time
from collections import deque
from dataclasses import replace

import numpy as np

from balance.ball import Ball
from catching.offasync import Pending, call_async
from catching.offwire import WorkerError, call
from catching.oracle import WINDOW
from catching.traj import Path
from returning.limits import tilt_n
from returning.plan import Planner, Strike
from returning.restitution import SPAN, Restitution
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
    stats: dict
    learn_out: tuple | None
    now: float

    def _learn(self, f, R, reset: bool, host=None) -> None:
        """The frame's point into the contacts' window; a contact SPAN s old (or the flight's last ones, when the
        filter starts a new flight: no more frames will come for them) measured and learned from. A contact is
        the filter's bounce count past the last frame's (`b_seen`, per flight): an external camera's views move
        the filter between frames (host/extfeed.py), its bounces too."""
        if reset:  # a new flight: the last one's contacts get what frames it had, the ball maybe changed
            self._new_flight()
            self._learnt(np.inf)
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
        """The contacts SPAN s old, in order: learned here (on the tick) or sent (off it), one out at a time."""
        off = getattr(self, "_off", None)
        while self.contacts and now > self.contacts[0][0] + SPAN:
            if off is not None and self.learn_out is not None:
                return  # (taken at a tick: `_learnt`, which sends the next)
            t_b, nth, paths, trim = self.contacts.pop(0)
            if not self.frames:
                continue
            t, z, C = zip(*self.frames)
            lv = self.level if self.level is not None and nth == 0 and paths is not None else None  # (the first: spin 0)
            args = (self.kappa, lv, t, z, C, t_b, _Plate(paths, self._strikes(), t_b), self.z_b, self.ball,
                    self.planner.law, trim)  # (the law: κ before this contact's own update, the level's prediction)
            if off is None:
                self._apply(learned(*args), lv)
                continue
            if off["mode"] == "wall":  # the real machine's: sent, taken at the tick it is back (`_learnt`), never waited for
                if (pending := call_async(learned, args)) is None:  # (its pipe busy: this contact again next tick)
                    self.contacts.insert(0, (t_b, nth, paths, trim))
                    return
                self.learn_out = (self.now if np.isfinite(now) else -np.inf, 0.0, pending, lv)
                return
            t0 = time.perf_counter()
            out, dt = call(learned, args)
            rtt = time.perf_counter() - t0
            off["waited"] += rtt  # (the worker's time, not the tick's: catching/offtick.py timed)
            self.stats["learn_s"].append(dt)
            self.learn_out = (self.now if np.isfinite(now) else -np.inf, rtt, out, lv)  # (sent at the host's time, as plans)
            if off["mode"] == "proc" or not np.isfinite(now):
                self._learnt(np.inf)

    def _new_flight(self) -> None:
        """A flight forgotten or a new one begun: a plan called for the last one is stale when back (catching/offtick.py
        drops results across `gen`, which Catch bumps at a re-arm or hand-off)."""
        if (o := self.__dict__.get("_off")) is not None:
            o["gen"] += 1

    def _learnt(self, t: float) -> None:
        """At a tick: the contact's result that is back (model: its call + round trip), applied; the next sent."""
        if self.learn_out is None:
            return
        at, rtt, out, lv = self.learn_out
        if isinstance(out, Pending):  # wall: whenever it is in
            if not out.ready():
                return
            self.learn_out = None
            try:
                out, dt = out.result()
            except WorkerError:  # (a dead or failed worker: the fit lost, the tick goes on)
                lost = self.stats.setdefault("lost", {})
                lost["_learn"] = lost.get("_learn", 0) + 1
                out = None
            else:
                self.stats["learn_s"].append(dt)
            if out is not None:
                self._apply(out, lv)
            if np.isfinite(t):
                self._contacts(t)
            return
        if t < at + rtt:
            return
        self.learn_out = None
        self._apply(out, lv)
        if np.isfinite(t):
            self._contacts(t)

    def _apply(self, out: tuple, lv) -> None:
        kappa, level, used = out
        self.kappa = kappa
        if lv is not None and level is not lv:  # (the host's Level, updated in place: the host holds it)
            lv.__dict__.update({k: v for k, v in level.__dict__.items() if k not in ("ik", "q0")})
        if used:
            self.planner.law = kappa.law()
            self.planner.sig = replace(SIGMAS, e=kappa.sd)

    def _strikes(self) -> tuple:
        return tuple(x.t_c for x in (self.strike, self.past[-1] if self.past else None) if x is not None)


def learned(kappa: Restitution, level: Level | None, t, z, C, t_b: float, plate: "_Plate", z_b: float, ball: Ball,
            law0, trim) -> tuple:
    """One contact: κ measured and updated (returning/restitution.py observe), then, for a flight's first, the
    level (host/level.py observe) -> (κ, level, κ used). In the worker, on copies; on the tick, in place."""
    m = kappa.observe(t, z, C, t_b, plate)
    if m is None:
        return kappa, level, False
    if level is not None:
        a, b, s = plate.paths
        tc = m["t"]
        level.observe(m, _pose(z_b, a.at(tc), b.at(tc), s.at(tc)), s.at(tc, 1), law0, ball, trim)
    return kappa, level, True


def _window(p: Path, t0: float, t1: float) -> Path:
    """p over [t0, t1] (the same segments: values there bit for bit), so a contact's plate crosses the pipe small."""
    out = Path.__new__(Path)
    out.segs = [x for x in p.segs if x.t1 >= t0 and x.t0 <= t1] or p.segs[-1:]
    out.state, out.t = p.state, p.t
    return out


class _Plate:
    """The plate as planned around a contact (paths; the strikes' contact times): Restitution.measure's `plate`."""

    def __init__(self, paths, strikes: tuple, t_b: float | None = None):
        self.paths = paths if paths is None or t_b is None else tuple(_window(p, t_b - 0.1, t_b + 0.1) for p in paths)
        self.strikes = strikes

    def __call__(self, t: float) -> tuple[np.ndarray, float, str]:
        if self.paths is None:
            return np.array([0.0, 0.0, 1.0]), 0.0, "passive"
        a, b, s = self.paths
        kind = "strike" if any(abs(t - tc) <= WINDOW for tc in self.strikes) else "passive"
        return tilt_n(a.at(t), b.at(t)), s.at(t, 1), kind
