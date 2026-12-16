"""The world's hands on the machine: what drags, rotates and hits it from outside to test its stability. Not the
host's: on the real machine these come from outside and the host only sees their effect; the plant applies them
(plant/loads.py), the pages draw them from frames. The three kinds and their fields: host/world/kinds.py.

    {type: sim, action: disturb, kind: drag | rotate | hit, ...fields}   -> an event, its response tracked
    {type: sim, action: stream, id?, vec, end?}                          -> a drag's or rotate's level now (the page's hand)

A hit ends by itself; a drag or a rotate acts while the hand streams it and ends when it lets go or goes quiet (TTL).
While a response is open the emulator samples the machine at the first look in
each multiple of SAMPLE s of plant time (host/emu/worldwire.py: on the plant's clock,
so the metrics are the same at any timescale or wall speed, and a function of the time alone, not of when the response
opened): the true pose less the pose the drives are told, the drives' peak torque share, the firmware's fault, the
ball; with a Space of its own, whether the machine stayed in the nominal motion space
(space/stops.py kinematic: joints and the meshes' margin, without the operational
error ball: where the machine is, not where a command may go).
"""

from __future__ import annotations

from collections import deque

import numpy as np

from plant.loads import NR
from host.world.kinds import HIT, STREAM, TTL, check_hit, phrase, resolve, tap
from host.world.world import nominal
from host.world import dstream
from host.world.ballcaps import gesture_caps
from host.base.rate import HOST_HZ
from host.base.refused import Refused
from host.world.readout import Readout
from host.world.response import Response, baseline

KEEP = 8  # events the frames list (the newest)
WINDOW = 0.3  # s of deviation before an event: its baseline
SAMPLE = 2.5e-3  # s between the live session's samples of an open response (a host slower than 400 Hz: every tick)
DRAWN = (
    "id",
    "kind",
    "on",
    "size",
    "unit",
    "at",
    "dir",
    "axis",
    "t0",
    "t1",
    "off",
    "say",
)  # what a frame says of an event


class Disturber:
    """One plant's hands: its events, their responses, the frames' view."""

    def __init__(self, plant, space=None):
        self.plant, self.space = plant, space  # space: a space/runtime.py Space of its own (None: not checked)
        self.events: deque = (
            deque()
        )  # every event not yet ended is kept (a stream's end reaches it); _trim keeps the rest to KEEP
        self.n, self.t_read = 0, plant.t
        self.rd = None  # the sampler's read of the plate and the ball (host/world/readout.py; not state)
        self.grid = -1  # the SAMPLE multiple it last sampled in
        self.carry = 0.0  # peak load a frame took since the last sample (the plant resets it then)
        self.recent: deque = deque()  # (t, deviation) over WINDOW: the next event's baseline
        self.radius = float(plant.m.geom("plate").size[0] * 1e3)
        self.tilt = 12.0  # deg: the balancer's cone; the ball's stream cap follows it

    stream_cap, hit_cap = (
        dstream.stream_cap,
        dstream.hit_cap,
    )  # the caps of a streamed level and of a hit, per target (the ball's: its own)

    def start(self, msg: dict, settle_ball=None) -> dict:
        """An event now (settle_ball: Balance's ball band, host/world/response.py); raises: refused, nothing changed."""
        p = self.plant
        ev = resolve(msg, self.radius)
        if ev["on"] == "ball":
            if ev["kind"] == "hit":
                check_hit(ev, self.hit_cap("ball"))
            t1 = dstream.ball(self, ev)
        else:
            stream = ev["kind"] != "hit"
            s, T = (np.zeros(1), None) if stream else tap(p._dt)
            if not stream:
                check_hit(ev, self.hit_cap("force"))
            vec = np.array(ev["axis"] if ev["on"] == "torque" else ev["dir"])
            rows = np.zeros((len(s), NR))
            col = dstream.COL[ev["on"]]
            rows[:, col : col + 3] = ev["size"] * s[:, None] * vec
            at = ev.get("at") or [0.0, 0.0]
            if all(p.ext.X[:, 0]):
                raise Refused(f"{len(p.ext.X)} loads already act: wait for one to end")
            ev["slot"] = p.ext.start(
                p.s,
                rows,
                1,
                (at[0] * 1e-3, at[1] * 1e-3, p.plate_top * 1e-3),
                "plate" if ev["on"] == "torque" else "world",
                hold=stream,
            )
            t1 = None if stream else p.t + T
        ev["say"] = phrase(ev)
        ev["pulse"] = p.t
        self.n += 1
        ev.update(id=self.n, t0=p.t, t1=t1, off=None)
        ev["response"] = Response(
            p.t, t1, baseline([d for t, d in self.recent if t >= p.t - WINDOW]), p.placed, settle_ball
        )
        self.events.append(ev)
        self._trim()
        return ev

    def _trim(self) -> None:
        """Forget the old events that do not act: the newest KEEP stay, and so does every older one still applied."""
        old = len(self.events) - KEEP
        if old > 0:
            self.events = deque(
                e for i, e in enumerate(self.events) if i >= old or (self.running(e) and self._acting(e))
            )

    def stream(self, eid, vec, end=False) -> None:
        dstream.stream(self, eid, vec, end)

    @staticmethod
    def running(e: dict) -> bool:
        """An event that has not ended (its `off` unset): what a frame counts as live."""
        return e["off"] is None

    def stop(self, eid: int) -> None:
        """Event eid ends now: its load comes off and its response opens again, settling from there."""
        p = self.plant
        for e in self.events:
            if e["id"] == eid and self.running(e) and self._acting(e):
                e["off"] = p.t
                e["response"].end_at(p.t)
                if e["on"] == "ball":
                    p.push[:] = 0.0
                else:
                    p.ext.stop(e["slot"])
                return
        raise ValueError(f"stream: no event {eid!r} acting")

    def _acting(self, e: dict) -> bool:
        if e["on"] == "ball":
            return bool(e.get("hold_force"))
        return self.plant.ext.active(e["slot"])

    def open(self) -> bool:
        return any(not e["response"].done for e in self.events)

    def loads(self) -> bool:
        """A stream acts: the session ticks until it ends (a stream the page dropped ends by TTL)."""
        return any(self.running(e) and e["kind"] != "hit" for e in self.events)

    def note(self, t: float, dev) -> None:
        """A deviation now: the window the next event's baseline is read from."""
        self.recent.append((t, np.asarray(dev, float)))
        while self.recent and self.recent[0][0] < t - WINDOW:
            self.recent.popleft()

    def _check(self):
        """What a response asks of the space: its own Space's nominal check, or nothing (None: not checked)."""
        space = self.space
        return None if space is None else (lambda q: nominal(space, q))

    def sample(self, t: float, dev, load: float, fault, ball, pose=None) -> None:
        """One sample of the machine for every open response (host/world/response.py)."""
        self.note(t, dev)
        check = self._check()
        for e in self.events:
            r = e["response"]
            if not r.done and t >= r.t0:
                r.sample(t, dev, load, fault, ball, pose, check)

    def tick(self, p, setpoint, fault) -> None:
        """One look on the plant's clock (the emulator's serving loop: host/emu/worldwire.py): lapsed streams end,
        and the first look in each SAMPLE s while a response is open samples it. setpoint: the pose the machine was told; fault():
        the firmware's."""
        dstream.expire(self, p)
        grid = int(p.t / SAMPLE + 1e-9)
        if grid == self.grid:
            return
        self.grid = grid
        if not self.open():
            return
        if self.rd is None or self.rd.plant is not p:
            self.rd = Readout(p)
        pose, ball = self.rd.read()  # once: the deviation and the peak's pose, the plant untouched
        load, self.carry = max(self.carry, float(p.load.max())), 0.0
        self.sample(p.t, pose - setpoint, load, fault(), ball, pose)

    def frame(self) -> dict:
        """What the pages draw: the events (newest KEEP), what was applied since the last frame."""
        p, m = self.plant, self.plant.ext.read()
        dt = max(p.t - self.t_read, p._dt)
        self.t_read = p.t
        evs = []
        for e in list(self.events)[-KEEP:]:
            live = self.running(e) and self._acting(e)
            row = {k: e[k] for k in DRAWN if k in e}
            evs.append(
                {**row, "live": live, "now": dstream.now(p, e) if live else None, "metrics": e["response"].metrics()}
            )
        return {
            "events": evs,
            "applied": applied(m, dt),
            "cap": {"stream": round(self.stream_cap("ball"), 6), "hit": round(self.hit_cap("ball"), 6)},
        }  # this ball's


def applied(m: dict, dt: float | None) -> dict:
    f = lambda v: [round(float(x), 5) for x in v]
    mean = (lambda v: f(v / dt)) if dt else (lambda v: f(v * 0))
    return {
        "dt": dt,
        "force": mean(m["impulse"]),
        "torque": mean(m["angular"]),
        "now": f(m["force"]),
        "nowTorque": f(m["torque"]),
        "fPeak": round(m["fPeak"], 5),
        "mPeak": round(m["mPeak"], 5),
    }


def hello(rate: float = HOST_HZ, ball=None, tilt: float = 12.0) -> dict:
    """`rate`: the host's tick (Hz): the samples are no closer than its ticks; `ball`: the machine's (the hands' ball
    caps are its own; the frames repeat them, another ball can come)."""
    return {"sample": max(SAMPLE, 1 / rate), "gesture": {**gesture_caps(STREAM, HIT, ball, tilt), "ttl": TTL}}
