"""The live loads of host/world/disturb.py: a force on the ball (the world's finger, `plant.push`), and a streamed level
the page sends while it holds (`{action: stream, vec}`: a hand dragging or rotating), ended when it lets go or goes quiet (TTL)."""

from __future__ import annotations

import math

import numpy as np

from host.base.refused import Refused
from plant.loads import NR
from host.world.ballcaps import hit_cap as ball_hit, stream_cap as ball_stream
from host.world.kinds import HIT, STREAM, TTL, phrase

COL = {"force": 0, "torque": 3}  # the column of an event's level in a profile's row (plant/loads.py)


def ball(self, ev: dict) -> float | None:
    """A load on the ball: a hit kicks it (an impulse: the ball's velocity), a drag is a force on its center (plant.push, world N)
    that the page streams; one at a time."""
    p = self.plant
    if not p.placed:
        raise Refused("the ball is not on the plate: place one first")
    u = np.array(ev["dir"])
    if ev["kind"] == "hit":
        R, _ = p.plate_frame()
        p.flush()  # the ball's velocity is MuJoCo's: at the clock first (plant/macro.py)
        p.kick((R.T @ u) * ev["size"] / p.ball.mass * 1e3)  # N·s / kg = m/s -> mm/s
        ev["last"] = ev["size"]
        return p.t
    if any(self.running(e) and e.get("on") == "ball" and e.get("hold_force") for e in self.events):
        raise Refused("a force on the ball acts already: end it first")
    p.push[:] = 0.0
    ev["hold_force"], ev["last"] = True, 0.0
    return None


def stream(self, eid, vec, end=False) -> None:
    """The level of streamed event `eid` (None: the newest live stream) now: `vec` [x, y, z] in the event's unit, held to
    its cap (Disturber.stream_cap); refused if it is not a live stream. `end`: it ends then (a stream that ended by itself,
    TTL, is not an error to end)."""
    p = self.plant
    live = [e for e in self.events if self.running(e) and e["kind"] != "hit"]
    e = next((e for e in self.events if e["id"] == eid), None) if eid is not None else (live[-1] if live else None)
    if e is None or not self.running(e) or e["kind"] == "hit":
        if end:
            return
        raise ValueError(f"stream: no live stream event {eid!r}")
    if end and vec is None:
        self.stop(e["id"])
        return
    ok = (
        isinstance(vec, (list, tuple))
        and len(vec) == 3
        and all(isinstance(x, (int, float)) and math.isfinite(x) for x in vec)
    )
    if not ok:
        raise ValueError(f"stream: vec {vec!r}: want [x, y, z]")
    v = np.asarray(vec, float)
    n, top = float(np.linalg.norm(v)), self.stream_cap(e["on"])
    if n > top:
        v = v * top / n
        n = top
    if e["on"] == "ball":
        p.push[:] = v
    else:
        row = np.zeros(NR)
        row[COL[e["on"]] :][:3] = v
        p.ext.set_row(e["slot"], row)
    if n > 1e-12:
        e["dir" if e["on"] != "torque" else "axis"] = (v / n).tolist()
    e["size"], e["last"], e["pulse"] = n, n, p.t
    e["say"] = phrase(e)
    if end:
        self.stop(e["id"])


def expire(self, p) -> None:
    """Streams the page stopped feeding end."""
    for e in self.events:
        if self.running(e) and e["kind"] != "hit" and p.t - e["pulse"] > TTL:
            self.stop(e["id"])


def now(p, e: dict) -> float | None:
    """The event's load this step, signed along its own direction (dir, axis): N or N·m."""
    if e["on"] == "ball":
        return round(float(e["last"]), 5) if e.get("hold_force") else None
    row = p.ext.row(e["slot"], p.s - 1)  # the step just applied (s: the next)
    if row is None:
        return None
    col, v = (0, e["dir"]) if e["on"] == "force" else (3, e["axis"])
    return round(float(np.dot(row[col : col + 3], v)), 5)


def stream_cap(self, on: str) -> float:
    """The cap of a streamed level on `on` (kinds.py STREAM; the ball's: its own, ballcaps.py)."""
    if on == "ball":
        return ball_stream(self.plant.ball, self.tilt) if self.plant.ball else 0.0
    return STREAM[on]


def hit_cap(self, on: str) -> float:
    """The cap of a hit on `on` (kinds.py HIT; the ball's: its own)."""
    if on == "ball":
        return ball_hit(self.plant.ball) if self.plant.ball else 0.0
    return HIT[on]
