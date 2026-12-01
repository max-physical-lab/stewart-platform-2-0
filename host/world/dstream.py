"""The live loads of host/world/disturb.py: a force on the ball (the world's finger, `plant.push`), and a streamed level
the page sends while it holds (`{action: stream, id, vec}`: a hand dragging), ended when it goes quiet (TTL)."""

from __future__ import annotations

import math

import numpy as np

from host.world.recipes import Refused
from host.world.ballcaps import hit_cap as ball_hit, stream_cap as ball_stream
from host.world.primitive import HIT, STREAM, TTL, phrase


def ball(self, ev: dict) -> float | None:
    """A load on the ball: a tap kicks it (an impulse: the ball's velocity), the rest is a force on its center
    (plant.push, world N) until stopped or its time is up; one at a time."""
    p = self.plant
    if not p.placed:
        raise Refused("the ball is not on the plate: place one first")
    u = np.array(ev["dir"])
    if ev["shape"] == "tap":
        R, _ = p.plate_frame()
        p.flush()  # the ball's velocity is MuJoCo's: at the clock first (plant/macro.py)
        p.kick((R.T @ u) * ev["size"] / p.ball.mass * 1e3)  # N·s / kg = m/s -> mm/s
        ev["last"] = ev["size"]
        return p.t
    if any(self.running(e) and e.get("on") == "ball" and e.get("hold_force") for e in self.events):
        raise Refused("a force on the ball acts already: stop it first")
    f = 0.0 if ev["shape"] == "stream" else ev["size"]
    p.push[:] = f * u
    ev["hold_force"], ev["last"] = True, f
    ev["T"] = None  # (T is a series' duration; a ball's load has none: a push holds for its `hold`)
    hold = ev.get("hold") if ev["shape"] == "push" else None
    return None if hold is None else p.t + hold

def stream(self, eid, vec, end=False) -> None:
    """The level of streamed event `eid` (None: the newest live stream) now: `vec` [x, y, z] in the event's unit,
    held to its cap (Disturber.stream_cap); refused if it is not a live stream. `end`: it ends then (a stream that ended by itself, TTL, is
    not an error to end)."""
    p = self.plant
    live = [e for e in self.events if self.running(e) and e.get("shape") == "stream"]
    e = next((e for e in self.events if e["id"] == eid), None) if eid is not None else (live[-1] if live else None)
    if e is None or not self.running(e) or e["shape"] != "stream":
        if end:
            return
        raise ValueError(f"stream: no live stream event {eid!r}")
    if end and vec is None:
        self.stop(e["id"])
        return
    ok = isinstance(vec, (list, tuple)) and len(vec) == 3 and all(isinstance(x, (int, float)) and math.isfinite(x) for x in vec)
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
        row = np.zeros(9)
        row[{"force": 0, "torque": 3, "base": 6}[e["on"]]:][:3] = v
        p.ext.set_row(e["slot"], row)
    if n > 1e-12:
        u = (v / n).tolist()
        e["dir" if e["on"] != "torque" else "axis"] = u
    e["size"], e["last"], e["pulse"] = n, n, p.t
    e["say"] = phrase(e)
    if end:
        self.stop(e["id"])

def expire(self, p) -> None:
    """Streams the page stopped feeding, and bounded ball forces whose time is up, end."""
    for e in self.events:
        if self.running(e) and e.get("on") == "ball" and e.get("hold_force") \
                and e["t1"] is not None and p.t >= e["t1"]:
            self.stop(e["id"])
        elif self.running(e) and e.get("shape") == "stream" and p.t - e["pulse"] > TTL:
            self.stop(e["id"])


def now(p, e: dict) -> float | None:
    """The event's load this step, signed along its own direction (dir, axis): N, N·m or m/s²."""
    if e.get("on") == "ball":
        return round(float(e["last"]), 5) if e.get("hold_force") else None
    row = None if e["kind"] == "weight" else p.ext.row(e["slot"], p.s - 1)  # the step just applied (s: the next)
    if row is None:
        return None
    col, v = {"force": (0, e.get("dir")), "torque": (3, e.get("axis")), "base": (6, e.get("dir"))}[e["on"]]
    return round(float(np.dot(row[col:col + 3], v if v is not None else (0.0, 0.0, 0.0))), 5)


def stream_cap(self, on: str) -> float:
    """The cap of a held or streamed level on `on` (primitive.py STREAM; the ball's: its own, ballcaps.py)."""
    if on == "ball":
        return ball_stream(self.plant.ball, self.tilt) if self.plant.ball else 0.0
    return STREAM[on]


def hit_cap(self, on: str) -> float:
    """The cap of a tap on `on` (primitive.py HIT; the ball's: its own)."""
    if on == "ball":
        return ball_hit(self.plant.ball) if self.plant.ball else 0.0
    return HIT[on]
