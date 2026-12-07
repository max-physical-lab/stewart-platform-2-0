"""The world's disturbances on the machine: what pushes, taps, loads and
shakes it from outside to test its stability. Not the host's: on the real
machine these come from outside and the host only sees their effect; the
plant applies them (plant/loads.py), the pages draw them from frames.
The kinds and their fields: host/world/recipes.py.

    {type: sim, action: disturb, kind, ...fields, seed?}   -> an event, its response tracked
    {type: sim, action: undisturb, id?}                    -> one (none: every one, and the weight) ends now
    {type: sim, action: disturb, target, kind, profile, ...}   -> the same event as one primitive (host/world/primitive.py)
    {type: sim, action: stream, id, vec}                   -> a streamed event's level now (the page's hand)

Each is deterministic in its fields and `seed` (the wind's; else drawn from
the world's stream and written in the event): a recorded event replays.
While a response is open the emulator samples the machine at the first look in
each multiple of SAMPLE s of plant time (host/emu/worldwire.py: on the plant's clock,
so the metrics are the same at any timescale or wall speed, and a function of the
time alone, not of when the response opened): the true pose less the pose the drives
are told, the drives' peak torque share, the firmware's fault, the ball; with a Space
of its own, whether the machine stayed in the nominal motion space
(space/stops.py kinematic: joints and the meshes' margin, without the operational
error ball: where the machine is, not where a command may go).
"""

from __future__ import annotations

import math
from collections import deque

import numpy as np

from hw.puck import puck_radius

from host.world.recipes import AXES, DOCK, KINDS, LIMITS, MASS_MAX, STAYS, Refused, check_peak, resolve
from host.world.world import nominal
from host.world import dstream
from host.world.ballcaps import gesture_caps
from host.world.primitive import HIT, STREAM, TTL, is_primitive, lower, phrase
from host.world.profiles import OPEN, series
from host.base.rate import HOST_HZ
from host.world.readout import Readout
from host.world.response import Response, baseline

KEEP = 8  # events the frames list (the newest)
WINDOW = 0.3  # s of deviation before an event: its baseline
SAMPLE = 2.5e-3  # s between the live session's samples of an open response (a host slower than 400 Hz: every tick)
DRAWN = (
    "id",
    "kind",
    "label",
    "shape",
    "on",
    "size",
    "unit",
    "at",
    "dir",
    "axis",
    "mass",
    "puck",
    "f",
    "f0",
    "f1",
    "T",
    "seed",
    "t0",
    "t1",
    "off",
    "open",
    "say",
    "cmd",
    "last",
)  # what a frame says of an event (a ball push's hold: frame())


class Disturber:
    """One plant's disturbances: its events, their responses, the frames' view."""

    def __init__(self, plant, space=None):
        self.plant, self.space = plant, space  # space: a space/runtime.py Space of its own (None: not checked)
        self.events: deque = deque()  # every event not yet ended is kept (undisturb reaches it); _trim keeps the rest to KEEP
        self.n, self.t_read = 0, plant.t
        self.rd = None  # the sampler's read of the plate and the ball (host/world/readout.py; not state)
        self.grid = -1  # the SAMPLE multiple it last sampled in
        self.carry = 0.0  # peak load a frame took since the last sample (the plant resets it then)
        self.recent: deque = deque()  # (t, deviation) over WINDOW: the next event's baseline
        self.radius = float(plant.m.geom("plate").size[0] * 1e3)
        self.tilt = 12.0  # deg: the balancer's cone; the ball's wind cap follows it

    stream_cap, hit_cap = dstream.stream_cap, dstream.hit_cap  # the caps of a held level and of a tap, per target (the ball's: its own)

    def start(self, msg: dict, rng: np.random.Generator, settle_ball=None) -> dict:
        """An event now (settle_ball: Balance's ball band, host/world/response.py); raises: refused, nothing changed."""
        p = self.plant
        cmd = {k: v for k, v in msg.items() if k not in ("type", "action")}
        ev = resolve(lower(msg) if is_primitive(msg) else msg, rng, self.radius)
        ev["cmd"] = cmd
        if ev["kind"] == "weight":
            self._weight(ev)
            t1 = None
        elif ev["on"] == "ball":
            check_peak(ev, series(ev["shape"], ev, p._dt)[0], self.hit_cap("ball") if ev["shape"] == "tap" else self.stream_cap("ball"))
            t1 = self._ball(ev)
        else:
            s, k, T = series(ev["shape"], ev, p._dt)
            check_peak(ev, s)
            vec = np.array(ev["axis"] if ev["on"] == "torque" else ev["dir"])
            rows = np.zeros((len(s), 9))
            col = {"force": 0, "torque": 3, "base": 6}[ev["on"]]
            rows[:, col : col + 3] = ev["size"] * s[:, None] * vec
            at = ev.get("at") or [0.0, 0.0]
            if all(p.ext.X[:, 0]):
                raise Refused(f"{len(p.ext.X)} disturbances already act: stop one first")
            ev["slot"] = p.ext.start(
                p.s,
                rows,
                k,
                (at[0] * 1e-3, at[1] * 1e-3, p.plate_top * 1e-3),
                "plate" if ev["on"] == "torque" else "world",
                base=ev["on"] == "base",
                hold=ev["shape"] in OPEN,
            )
            ev["T"], t1 = T, None if ev["shape"] in OPEN else p.t + T
        ev["say"] = phrase(ev)
        ev["pulse"] = p.t
        self.n += 1
        ev.update(id=self.n, t0=p.t, t1=t1, off=None)
        ev["response"] = Response(p.t, t1, baseline([d for t, d in self.recent if t >= p.t - WINDOW]), p.placed, settle_ball)
        self.events.append(ev)
        self._trim()
        return ev

    def _trim(self) -> None:
        """Forget the old events that do not act: the newest KEEP stay, and so does every older one still applied (a Hold
        that acts is ended only by undisturb, which finds it here, not in the frame's list)."""
        old = len(self.events) - KEEP
        if old > 0:
            self.events = deque(e for i, e in enumerate(self.events) if i >= old or (self.running(e) and self._acting(e)))

    def _ball(self, ev: dict) -> float | None:
        return dstream.ball(self, ev)

    def stream(self, eid, vec, end=False) -> None:
        dstream.stream(self, eid, vec, end)

    @staticmethod
    def running(e: dict) -> bool:
        """An event that has not ended (its `off` unset): what a stop, a weight's replacement and a frame count as live."""
        return e["off"] is None

    def _weight(self, ev: dict) -> None:
        p, at = self.plant, ev["at"]
        if p.placed and ev["mass"] > 0:  # not set down on the ball
            b = p.ball_state()["pos"]
            clear = p.ball.radius_mm + 1e3 * puck_radius(ev["mass"]) + 2.0
            if math.hypot(b[0] - at[0], b[1] - at[1]) < clear:
                raise Refused(f"weight: the ball is within {clear:.0f} mm of there: set it down elsewhere")
        p.flush()  # the model changes now: MuJoCo at the clock first (plant/macro.py)
        try:
            p.ext.weight(p.m, ev["mass"], (at[0] * 1e-3, at[1] * 1e-3))  # raises before anything changed
        except ValueError as e:
            raise Refused(str(e)) from None
        for e in self.events:  # one weight: it replaces the last (its response ends as it stood: the new one's sag is not its)
            if e["kind"] == "weight" and self.running(e):
                e["off"] = p.t
                e["response"].close()
        if ev["mass"] > 0:  # the frame's, in mm
            pk = p.ext.puck
            ev["puck"] = {"mass": pk["mass"], "xy": [1e3 * x for x in pk["xy"]], "radius": 1e3 * pk["radius"], "height": 1e3 * pk["height"]}
        p._forward()

    def stop(self, eid=None) -> None:
        """Event eid ends now (None: every profile, and the weight comes off, listed or not)."""
        p, hit, weight = self.plant, False, eid is None
        for e in self.events:
            acting = self.running(e) and self._acting(e)
            if (eid is None or e["id"] == eid) and acting:
                hit = True
                e["off"] = p.t
                e["response"].end_at(p.t)  # a weight's: open again, settling from its lift
                if e["kind"] == "weight":
                    weight = True
                elif e["on"] == "ball":
                    p.push[:] = 0.0
                else:
                    p.ext.stop(e["slot"])
        if eid is None:
            p.ext.stop()
            p.push[:] = 0.0
        if weight:
            p.flush()
            p.ext.weight(p.m, 0.0)
            p._forward()
        if eid is not None and not hit:
            raise ValueError(f"undisturb: no event {eid!r} acting")

    def acting(self) -> bool:
        """A load is applied now, listed or not: the weight, or an event still acting (every event, not the frame's newest KEEP)."""
        return any(self.running(e) and self._acting(e) for e in self.events)

    def _acting(self, e: dict) -> bool:
        if e["kind"] == "weight":
            return True
        if e["on"] == "ball":
            return bool(e.get("hold_force"))
        return self.plant.ext.active(e["slot"])

    def open(self) -> bool:
        return any(not e["response"].done for e in self.events)

    def loads(self) -> bool:
        """A stream or a force on the ball acts: the session ticks until it ends (a stream the page dropped ends by TTL)."""
        return any(self.running(e) and (e.get("shape") == "stream" or e.get("hold_force")) for e in self.events)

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
        """What the pages draw: the events (newest KEEP), the weight, what was applied since the last frame."""
        p, m = self.plant, self.plant.ext.read()
        dt = max(p.t - self.t_read, p._dt)
        self.t_read = p.t
        evs = []
        for e in list(self.events)[-KEEP:]:
            live = self.running(e) and self._acting(e)
            row = {k: e[k] for k in DRAWN if k in e}
            if e.get("on") == "ball" and e.get("shape") == "push":  # a ball's push has no series T: its hold is its duration
                row["hold"] = e.get("hold")
            evs.append({**row, "live": live, "now": dstream.now(p, e) if live else None, "metrics": e["response"].metrics()})
        puck = next((e["puck"] for e in reversed(self.events) if e["kind"] == "weight" and self.running(e) and "puck" in e), None)
        return {
            "events": evs,
            "weight": puck,
            "acting": self.acting(),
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
        "base": f(m["base"]),
        "fPeak": round(m["fPeak"], 5),
        "mPeak": round(m["mPeak"], 5),
    }


def hello(rate: float = HOST_HZ, ball=None, tilt: float = 12.0) -> dict:
    """`rate`: the host's tick (Hz): the samples are no closer than its ticks; `ball`: the machine's (the gestures' ball
    caps are its own; the frames repeat them, another ball can come)."""
    return {
        "kinds": KINDS,
        "limits": LIMITS,
        "massMax": MASS_MAX,
        "axes": list(AXES),
        "sample": max(SAMPLE, 1 / rate),
        "gesture": {**gesture_caps(STREAM, HIT, ball, tilt), "ttl": TTL},
        "dock": {"presets": DOCK, "stays": list(STAYS), "windS": KINDS["wind"]["T"]},
    }
