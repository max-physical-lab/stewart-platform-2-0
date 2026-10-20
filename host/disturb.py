"""The world's disturbances on the machine: what pushes, taps, loads and
shakes it from outside to test its stability. Not the host's: on the real
machine these come from outside and the host only sees their effect; the
plant applies them (balance/external.py), the pages draw them from frames.
The kinds and their fields: host/kinds.py.

    {type: sim, action: disturb, kind, ...fields, seed?}   -> an event, its response tracked
    {type: sim, action: undisturb, id?}                    -> one (none: every one, and the weight) ends now
    {type: sim, action: disturb, target, kind, profile, ...}   -> the same event as one primitive (host/primitive.py)
    {type: sim, action: stream, id, vec}                   -> a streamed event's level now (the page's hand)

Each is deterministic in its fields and `seed` (the wind's; else drawn from
the world's stream and written in the event): a recorded event replays.
While a response is open the session samples the machine on the host tick that
first reaches each multiple of SAMPLE s of simulated time (host/runner.py `on_tick`,
before the tick sets its setpoint, as the event it replaced did: a Python entry the
tick makes anyway, on the plant's clock, so the metrics are the same at any timescale
or wall speed, and a function of the time alone, not of when the response opened): the true pose less the host's setpoint, the drives'
peak torque share, the firmware's fault, the ball; the motion space is the
nominal one (host/nominal.py: joints and the meshes' margin, without the
operational error ball: where the machine is, not where a command may go),
asked of the certify worker (host/certify.py `inside`) so the session thread
never runs a mesh query (the first alone is 219 ms, the rest 12 ms each).
"""

from __future__ import annotations

import math
from collections import deque

import numpy as np

from balance.external import puck_radius
from balance.scenarios import SETTLE_MM

from .kinds import AXES, KINDS, LIMITS, MASS_MAX, Refused, check_peak, resolve
from .nominal import nominal  # noqa: F401 — also host/trial.py's
from . import dstream
from .ballcaps import hit_cap, stream_cap
from .primitive import HIT, STREAM, TTL, is_primitive, lower, phrase
from .profiles import OPEN, series
from .rate import RATE
from .readout import Readout
from .response import Response, baseline

ACTIONS = ("disturb", "undisturb", "stream")
KEEP = 8  # events the frames list (the newest)
WINDOW = 0.3  # s of deviation before an event: its baseline
SAMPLE = 2.5e-3  # s between the live session's samples of an open response (a host slower than 400 Hz: every tick)
DRAWN = ("id", "kind", "label", "shape", "on", "size", "unit", "at", "dir", "axis", "mass", "puck", "f", "f0", "f1",
         "T", "seed", "t0", "t1", "off", "open", "say", "cmd", "last")  # what a frame says of an event


class Disturber:
    """One plant's disturbances: its events, their responses, the frames' view."""

    def __init__(self, plant, space=None):
        self.plant, self.space = plant, space  # space: a twin/space.py Space of its own (None: not checked)
        self.events: deque = deque(maxlen=64)
        self.n, self.t_read = 0, plant.t
        self.rd = None  # the sampler's read of the plate and the ball (host/readout.py; not state)
        self.hook, self.grid = None, -1  # the sampler on the runner (not state), the SAMPLE multiple it last sampled in
        self.carry = 0.0  # peak load a frame took since the last sample (the plant resets it then)
        self.certifier = None  # the session's (host/certify.py): where the space is asked (not state)
        self.recent: deque = deque()  # (t, deviation) over WINDOW: the next event's baseline
        self.radius = float(plant.m.geom("plate").size[0] * 1e3)
        self.tilt = 12.0  # deg: the balancer's cone (the session's spec: of(live)); the ball's wind cap follows it

    def stream_cap(self, on: str) -> float:
        """The cap of a held or streamed level on `on` (primitive.py STREAM; the ball's: its own, ballcaps.py)."""
        if on == "ball":
            return stream_cap(self.plant.ball, self.tilt) if self.plant.ball else 0.0
        return STREAM[on]

    def hit_cap(self, on: str) -> float:
        if on == "ball":
            return hit_cap(self.plant.ball) if self.plant.ball else 0.0
        return HIT[on]

    def __getstate__(self) -> dict:
        return {**self.__dict__, "space": None, "hook": None, "certifier": None, "rd": None}  # the restarted process's own (host/snapshot.py)

    def start(self, msg: dict, rng: np.random.Generator, settle_ball=None) -> dict:
        """An event now (settle_ball: Balance's ball band, host/response.py); raises: refused, nothing changed."""
        p = self.plant
        cmd = {k: v for k, v in msg.items() if k not in ("type", "action")}
        ev = resolve(lower(msg) if is_primitive(msg) else msg, rng, self.radius)
        ev["cmd"] = cmd
        if ev["kind"] == "weight":
            self._weight(ev)
            t1 = None
        elif ev["on"] == "ball":
            check_peak(ev, series(ev["shape"], ev, p._dt)[0],
                       self.hit_cap("ball") if ev["shape"] == "tap" else self.stream_cap("ball"))
            t1 = self._ball(ev)
        else:
            s, k, T = series(ev["shape"], ev, p._dt)
            check_peak(ev, s)
            vec = np.array(ev["axis"] if ev["on"] == "torque" else ev["dir"])
            rows = np.zeros((len(s), 9))
            col = {"force": 0, "torque": 3, "base": 6}[ev["on"]]
            rows[:, col:col + 3] = ev["size"] * s[:, None] * vec
            at = ev.get("at") or [0.0, 0.0]
            if all(p.ext.X[:, 0]):
                raise Refused(f"{len(p.ext.X)} disturbances already act: stop one first")
            ev["slot"] = p.ext.start(p.s, rows, k, (at[0] * 1e-3, at[1] * 1e-3, p.plate_top * 1e-3),
                                     "plate" if ev["on"] == "torque" else "world", base=ev["on"] == "base",
                                     hold=ev["shape"] in OPEN)
            ev["T"], t1 = T, None if ev["shape"] in OPEN else p.t + T
        ev["say"] = phrase(ev)
        ev["pulse"] = p.t
        self.n += 1
        ev.update(id=self.n, t0=p.t, t1=t1, off=None)
        ev["response"] = Response(p.t, t1, baseline([d for t, d in self.recent if t >= p.t - WINDOW]), p.placed,
                                  settle_ball if p.placed else None)
        self.events.append(ev)
        return ev

    def _ball(self, ev: dict) -> float | None:
        return dstream.ball(self, ev)

    def stream(self, eid, vec, end=False) -> None:
        dstream.stream(self, eid, vec, end)

    def _weight(self, ev: dict) -> None:
        p, at = self.plant, ev["at"]
        if p.placed and ev["mass"] > 0:  # not set down on the ball
            b = p.ball_state()["pos"]
            clear = 1e3 * (p.ball.radius + puck_radius(ev["mass"])) + 2.0
            if math.hypot(b[0] - at[0], b[1] - at[1]) < clear:
                raise Refused(f"weight: the ball is within {clear:.0f} mm of there: set it down elsewhere")
        p.flush()  # the model changes now: MuJoCo at the clock first (balance/macro.py)
        try:
            p.ext.weight(p.m, ev["mass"], (at[0] * 1e-3, at[1] * 1e-3))  # raises before anything changed
        except ValueError as e:
            raise Refused(str(e)) from None
        for e in self.events:  # one weight: it replaces the last (its response ends as it stood: the new one's sag is not its)
            if e["kind"] == "weight" and e["off"] is None:
                e["off"] = p.t
                e["response"].close()
        if ev["mass"] > 0:  # the frame's, in mm
            pk = p.ext.puck
            ev["puck"] = {"mass": pk["mass"], "xy": [1e3 * x for x in pk["xy"]], "radius": 1e3 * pk["radius"],
                          "height": 1e3 * pk["height"]}
        p._forward()

    def stop(self, eid=None) -> None:
        """Event eid ends now (None: every profile, and the weight comes off, listed or not)."""
        p, hit, weight = self.plant, False, eid is None
        for e in self.events:
            acting = e["off"] is None and self._acting(e)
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
        return any(e["off"] is None and (e.get("shape") == "stream" or e.get("hold_force")) for e in self.events)

    def note(self, t: float, dev) -> None:
        """A deviation now: the window the next event's baseline is read from."""
        self.recent.append((t, np.asarray(dev, float)))
        while self.recent and self.recent[0][0] < t - WINDOW:
            self.recent.popleft()

    def _check(self):
        """What a response asks of the space: the certify worker's `inside` (a Future), else the session's own Space."""
        w = getattr(self.certifier, "worker", None)
        if w is not None:
            return lambda q: w.call("inside", [float(x) for x in q])
        return None if self.space is None else (lambda q: nominal(self.space, q))

    def sample(self, t: float, dev, load: float, fault, ball, pose=None) -> None:
        """One sample of the machine for every open response (host/response.py)."""
        self.note(t, dev)
        check = self._check()
        for e in self.events:
            r = e["response"]
            if not r.done and t >= r.t0:
                r.sample(t, dev, load, fault, ball, pose, check)

    def arm(self, live) -> None:
        """The session samples every SAMPLE s while a response is open (its runner's tick hooks)."""
        self.certifier = live.certifier
        if self.hook is None or self.hook not in live.runner.on_tick:
            self.hook = lambda p, live=live: self._tick(p, live)
            live.runner.on_tick.append(self.hook)

    def _tick(self, p, live):
        """On a host tick (False: no response is open, the hook ends)."""
        if live.plant is not p or not (self.open() or self.loads()):  # rebuilt meanwhile, or all done
            return False
        dstream.expire(self, p)
        grid = int(p.t / SAMPLE + 1e-9)
        if grid == self.grid:
            return None
        self.grid = grid
        if not self.open():
            return None
        if self.rd is None or self.rd.plant is not p:
            self.rd = Readout(p)
        pose, ball = self.rd.read()  # once: the deviation and the peak's pose, the plant untouched
        load, self.carry = max(self.carry, float(p.load.max())), 0.0
        self.sample(p.t, pose - live.host.setpoint, load, live.runner.machine.status().fault,
                    ball, pose)
        return None

    def frame(self) -> dict:
        """What the pages draw: the events (newest KEEP), the weight, what was applied since the last frame."""
        p, m = self.plant, self.plant.ext.read()
        dt = max(p.t - self.t_read, p._dt)
        self.t_read = p.t
        evs = []
        for e in list(self.events)[-KEEP:]:
            live = e["off"] is None and self._acting(e)
            evs.append({**{k: e[k] for k in DRAWN if k in e}, "live": live, "now": _now(p, e) if live else None,
                        "metrics": e["response"].metrics()})
        puck = next((e["puck"] for e in reversed(self.events) if e["kind"] == "weight" and e["off"] is None
                     and "puck" in e), None)
        return {"events": evs, "weight": puck, "applied": applied(m, dt),
                "cap": {"stream": round(self.stream_cap("ball"), 6), "hit": round(self.hit_cap("ball"), 6)}}  # the ball's, for this ball


def _now(p, e: dict) -> float | None:
    """The event's load this step, signed along its own direction (dir, axis): N, N·m or m/s²."""
    if e.get("on") == "ball":
        return round(float(e["last"]), 5) if e.get("hold_force") else None
    row = None if e["kind"] == "weight" else p.ext.row(e["slot"], p.s - 1)  # the step just applied (s: the next)
    if row is None:
        return None
    col, v = {"force": (0, e.get("dir")), "torque": (3, e.get("axis")), "base": (6, e.get("dir"))}[e["on"]]
    return round(float(np.dot(row[col:col + 3], v)), 5)


def applied(m: dict, dt: float | None) -> dict:
    f = lambda v: [round(float(x), 5) for x in v]  # noqa: E731
    mean = (lambda v: f(v / dt)) if dt else (lambda v: f(v * 0))
    return {"dt": dt, "force": mean(m["impulse"]), "torque": mean(m["angular"]), "now": f(m["force"]),
            "nowTorque": f(m["torque"]), "base": f(m["base"]), "fPeak": round(m["fPeak"], 5), "mPeak": round(m["mPeak"], 5)}


def of(live, space: bool = True) -> Disturber:
    """The session's Disturber for its current plant (a rebuilt machine: a new one, the old dropped),
    with (space) a motion space platform of its own in a server."""
    d = getattr(live, "disturber", None)
    if d is not None and d.plant is not live.plant:
        d = live.disturber = None
    if d is None:
        d = live.disturber = Disturber(live.plant)
    d.tilt = float(getattr(getattr(live, "spec", None), "tilt_max", d.tilt))
    if (space and d.space is None and getattr(live, "safety", None) is not None
            and getattr(live.certifier, "worker", None) is None):  # a worker answers the checks
        from twin.space import Space  # noqa: PLC0415 — the session's engine, built by Safety
        d.space = Space(live.safety.srv)
    return d


def command(live, msg: dict) -> None:
    """A page's disturb or undisturb (host/commands.py)."""
    if msg["action"] == "stream":
        of(live).stream(msg.get("id"), msg.get("vec"), msg.get("end") is True)
    elif msg["action"] == "disturb":  # in Balance it has settled when the ball has (balance/scenarios.py)
        band = (tuple(live.spec.target), SETTLE_MM) if live.mode == "balance" else None
        d = of(live)
        d.note(live.plant.t, live.plant.pose() - live.host.setpoint)  # the baseline has now in it
        d.start(msg, live.rng, band)
        d.arm(live)
    else:
        d = of(live)
        d.stop(msg.get("id"))
        d.arm(live)  # a lifted weight's response is open again


def observe(live, world, load) -> dict:
    """The frame's `disturb` (host/report.py; world: the frame's true pose, load: the drives' peak the frame
    took, which the plant forgets: carried to the next sample), the baseline window fed."""
    d = of(live, space=False)  # from the first frame: the first event's baseline has its window
    d.note(live.plant.t, np.asarray(world) - live.host.setpoint)
    d.carry = max(d.carry, float(np.max(load))) if d.open() else 0.0  # only for responses to be sampled
    if d.open() or d.loads():  # restored from a snapshot: its sampler is on the new runner again
        d.arm(live)
    return d.frame()


def hello(rate: float = RATE, ball=None, tilt: float = 12.0) -> dict:
    """`rate`: the host's tick (Hz): the samples are no closer than its ticks; `ball`: the machine's (the gestures' ball
    caps are its own; the frames repeat them, another ball can come)."""
    cap = {} if ball is None else {"stream": {"ball": stream_cap(ball, tilt)}, "hit": {"ball": hit_cap(ball)}}
    return {"kinds": KINDS, "limits": LIMITS, "massMax": MASS_MAX, "axes": list(AXES), "sample": max(SAMPLE, 1 / rate),
            "gesture": {"stream": {**STREAM, **cap.get("stream", {})}, "hit": {**HIT, **cap.get("hit", {})}, "ttl": TTL}}
