"""The world's disturbances on the machine: what pushes, taps, loads and
shakes it from outside to test its stability. Not the host's: on the real
machine these come from outside and the host only sees their effect; the
plant applies them (balance/external.py), the pages draw them from frames.
The kinds and their fields: host/kinds.py.

    {type: sim, action: disturb, kind, ...fields, seed?}   -> an event, its response tracked
    {type: sim, action: undisturb, id?}                    -> one (none: every one, and the weight) ends now

Each is deterministic in its fields and `seed` (the wind's; else drawn from
the world's stream and written in the event): a recorded event replays.
While a response is open the session samples the machine every SAMPLE s of
simulated time (host/runner.py `at`: on the plant's clock, so the metrics
are the same at any timescale or wall speed): the true pose less the host's
setpoint, the drives' peak torque share, the firmware's fault, the ball; the
motion space is the nominal one (joints and the meshes' margin, without the
operational error ball: where the machine is, not where a command may go).
"""

from __future__ import annotations

import math
from collections import deque

import numpy as np

from balance.external import puck_radius
from balance.scenarios import SETTLE_MM

from .kinds import AXES, KINDS, LIMITS, MASS_MAX, Refused, check_peak, resolve
from .profiles import series
from .response import Response, baseline

ACTIONS = ("disturb", "undisturb")
KEEP = 8  # events the frames list (the newest)
WINDOW = 0.3  # s of deviation before an event: its baseline
SAMPLE = 2e-3  # s between the live session's samples of an open response
DRAWN = ("id", "kind", "label", "shape", "on", "size", "unit", "at", "dir", "axis", "mass", "puck", "f", "f0", "f1",
         "T", "seed", "t0", "t1", "off")  # what a frame says of an event


def nominal(space, pose) -> bool:
    """The pose inside the machine's motion space as it is, without the operational error ball
    (twin/space.py Space's engine): it closes, every joint and partner range holds, and no two
    parts come closer than the space's margin (the meshes)."""
    from space.kinematic import kinematic  # noqa: PLC0415 — the engine's process only
    sp = space.srv.space
    with space.srv.lock:
        P = space._platform()
        P.reset()  # from zero: the branch the machine is on, not the last check's
        k = kinematic(P, [float(x) for x in pose], sp.limits, sp.partners, None)
        if k["stop"] is not None:
            return False
        rep = sp.collider.check(sp.collider.placement.pose_state(k["r"]), margin=sp.margin)
        return not rep["collisions"] and not rep["near"]


class Disturber:
    """One plant's disturbances: its events, their responses, the frames' view."""

    def __init__(self, plant, space=None):
        self.plant, self.space = plant, space  # space: a twin/space.py Space of its own (None: not checked)
        self.events: deque = deque(maxlen=64)
        self.n, self.t_read, self.armed = 0, plant.t, False
        self.recent: deque = deque()  # (t, deviation) over WINDOW: the next event's baseline
        self.radius = float(plant.m.geom("plate").size[0] * 1e3)

    def __getstate__(self) -> dict:
        return {**self.__dict__, "space": None}  # the restarted process's own (host/snapshot.py)

    def start(self, msg: dict, rng: np.random.Generator, settle_ball=None) -> dict:
        """An event now (settle_ball: Balance's ball band, host/response.py); raises: refused, nothing changed."""
        p = self.plant
        ev = resolve(msg, rng, self.radius)
        if ev["kind"] == "weight":
            self._weight(ev)
            t1 = None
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
                                     "plate" if ev["on"] == "torque" else "world", base=ev["on"] == "base")
            ev["T"], t1 = T, p.t + T
        self.n += 1
        ev.update(id=self.n, t0=p.t, t1=t1, off=None)
        ev["response"] = Response(p.t, t1, baseline([d for t, d in self.recent if t >= p.t - WINDOW]), p.placed,
                                  settle_ball if p.placed else None)
        self.events.append(ev)
        return ev

    def _weight(self, ev: dict) -> None:
        p, at = self.plant, ev["at"]
        if p.placed and ev["mass"] > 0:  # not set down on the ball
            b = p.ball_state()["pos"]
            clear = 1e3 * (p.ball.radius + puck_radius(ev["mass"])) + 2.0
            if math.hypot(b[0] - at[0], b[1] - at[1]) < clear:
                raise Refused(f"weight: the ball is within {clear:.0f} mm of there: set it down elsewhere")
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
            acting = e["off"] is None and (e["kind"] == "weight" or p.ext.active(e["slot"]))
            if (eid is None or e["id"] == eid) and acting:
                hit = True
                e["off"] = p.t
                e["response"].end_at(p.t)  # a weight's: open again, settling from its lift
                if e["kind"] == "weight":
                    weight = True
                else:
                    p.ext.stop(e["slot"])
        if eid is None:
            p.ext.stop()
        if weight:
            p.ext.weight(p.m, 0.0)
            p._forward()
        if eid is not None and not hit:
            raise ValueError(f"undisturb: no event {eid!r} acting")

    def open(self) -> bool:
        return any(not e["response"].done for e in self.events)

    def note(self, t: float, dev) -> None:
        """A deviation now: the window the next event's baseline is read from."""
        self.recent.append((t, np.asarray(dev, float)))
        while self.recent and self.recent[0][0] < t - WINDOW:
            self.recent.popleft()

    def sample(self, t: float, dev, load: float, fault, ball, pose=None) -> None:
        """One sample of the machine for every open response (host/response.py)."""
        self.note(t, dev)
        check = None if self.space is None else (lambda q: nominal(self.space, q))
        for e in self.events:
            r = e["response"]
            if not r.done and t >= r.t0:
                r.sample(t, dev, load, fault, ball, pose, check)

    def arm(self, live) -> None:
        """The session samples every SAMPLE s while a response is open (its runner's events)."""
        if not self.armed:
            self.armed = True
            live.runner.at(self.plant.t + SAMPLE, lambda p, live=live: self._tick(live))

    def _tick(self, live) -> None:
        p = self.plant
        if live.plant is not p:  # rebuilt meanwhile
            return
        if self.space is None:
            of(live)  # restored from a snapshot (the Space is not kept): checked again
        st = live.runner.machine.status()
        pose = p.pose()
        self.sample(p.t, pose - live.host.setpoint, float(p.load.max()), st.fault,
                    p.ball_state()["pos"][:2] if p.placed else None, pose)
        self.armed = False
        if self.open():
            self.arm(live)

    def frame(self) -> dict:
        """What the pages draw: the events (newest KEEP), the weight, what was applied since the last frame."""
        p, m = self.plant, self.plant.ext.read()
        dt = max(p.t - self.t_read, p._dt)
        self.t_read = p.t
        evs = []
        for e in list(self.events)[-KEEP:]:
            live = e["off"] is None and (e["kind"] == "weight" or p.ext.active(e["slot"]))
            evs.append({**{k: e[k] for k in DRAWN if k in e}, "live": live, "now": _now(p, e) if live else None,
                        "metrics": e["response"].metrics()})
        puck = next((e["puck"] for e in reversed(self.events) if e["kind"] == "weight" and e["off"] is None
                     and "puck" in e), None)
        return {"events": evs, "weight": puck, "applied": applied(m, dt)}


def _now(p, e: dict) -> float | None:
    """The event's load this step, signed along its own direction (dir, axis): N, N·m or m/s²."""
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
    if space and d.space is None and getattr(live, "safety", None) is not None:
        from twin.space import Space  # noqa: PLC0415 — the session's engine, built by Safety
        d.space = Space(live.safety.space.srv)
    return d


def command(live, msg: dict) -> None:
    """A page's disturb or undisturb (host/commands.py)."""
    if msg["action"] == "disturb":  # in Balance it has settled when the ball has (balance/scenarios.py)
        band = (tuple(live.spec.target), SETTLE_MM) if live.mode == "balance" else None
        d = of(live)
        d.note(live.plant.t, live.plant.pose() - live.host.setpoint)  # the baseline has now in it
        d.start(msg, live.rng, band)
        d.arm(live)
    else:
        d = of(live)
        d.stop(msg.get("id"))
        d.arm(live)  # a lifted weight's response is open again


def observe(live, world) -> dict:
    """The frame's `disturb` (host/report.py; world: the frame's true pose), the baseline window fed."""
    d = of(live, space=False)  # from the first frame: the first event's baseline has its window
    d.note(live.plant.t, np.asarray(world) - live.host.setpoint)
    return d.frame()


def hello() -> dict:
    return {"kinds": KINDS, "limits": LIMITS, "massMax": MASS_MAX, "axes": list(AXES), "sample": SAMPLE}
