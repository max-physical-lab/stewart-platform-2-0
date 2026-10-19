"""The world's disturbances on the machine: what pushes, taps, loads and
shakes it from outside to test its stability. Not the host's: on the real
machine these come from outside and the host only sees their effect; the
plant applies them (balance/external.py), the pages draw them from frames.

A disturbance is a time shape (host/profiles.py: tap, push, sine, chirp,
wind) × what it acts on: `force` (N, at a point on the plate top `at` [x, y]
mm in the plate's frame, along `dir`, world), `torque` (N·m, a pure couple
about `axis`: roll | pitch | yaw or a vector, the plate's frame) or `base`
(m/s², the table's acceleration along `dir`, world: balance/external.py's
gravity); `size` is the shape's magnitude (a tap's: the impulse, N·s, N·m·s,
m/s). Or a `weight`: a steel puck of `mass` kg standing on the plate at `at`
(a real body: its weight, moment arm and inertia; in contact with the ball).
KINDS are the presets the pages offer; a command may override any field.

    {type: sim, action: disturb, kind, ...fields, seed?}   -> an event, its response tracked
    {type: sim, action: undisturb, id?}                    -> one (none: all, and the weight) ends now

Each is deterministic in its fields and `seed` (the wind's; else drawn from
the world's stream and written in the event): a recorded event replays.
"""

from __future__ import annotations

import math
from collections import deque

import numpy as np

from balance.scenarios import SETTLE_MM

from .profiles import SHAPES, series
from .response import Response, baseline

ON = {"force": "N", "torque": "N·m", "base": "m/s²"}
# the largest magnitude a command may ask (a wild drag must not throw the plant into the next room)
LIMITS = {"tap": {"force": 2.0, "torque": 0.2, "base": 1.0}, "push": {"force": 60.0, "torque": 6.0, "base": 30.0}}
for _s in ("sine", "chirp", "wind"):
    LIMITS[_s] = LIMITS["push"]
MASS_MAX = 1.0  # kg
AXES = {"roll": [1, 0, 0], "pitch": [0, 1, 0], "yaw": [0, 0, 1]}
KINDS = {
    "tap": {"label": "Hammer tap", "shape": "tap", "on": "force", "size": 0.05, "ms": 2.0, "at": [80, 0], "dir": [0, 0, -1]},
    "push": {"label": "Hand push", "shape": "push", "on": "force", "size": 4.0, "rise": 0.15, "hold": 1.5, "at": [0, 0],
             "dir": [1, 0, 0]},
    "step": {"label": "Step load", "shape": "push", "on": "force", "size": 3.0, "rise": 0.0, "hold": 3.0, "at": [80, 0],
             "dir": [0, 0, -1]},
    "weight": {"label": "Weight", "mass": 0.1, "at": [80, 0]},
    "sine": {"label": "Sinusoid", "shape": "sine", "on": "force", "size": 1.0, "f": 4.0, "T": 4.0, "at": [0, 0],
             "dir": [0, 0, -1]},
    "chirp": {"label": "Chirp 0.5–30 Hz", "shape": "chirp", "on": "force", "size": 1.0, "f0": 0.5, "f1": 30.0, "T": 20.0,
              "at": [0, 0], "dir": [0, 0, -1]},
    "wind": {"label": "Wind", "shape": "wind", "on": "force", "size": 0.5, "mean": 2.0, "lo": 0.2, "hi": 6.0, "T": 10.0,
             "at": [0, 0], "dir": [1, 0, 0]},
    "twist": {"label": "Twist", "shape": "tap", "on": "torque", "size": 0.01, "ms": 5.0, "axis": "yaw"},
    "shake": {"label": "Table shake", "shape": "sine", "on": "base", "size": 2.0, "f": 3.0, "T": 4.0, "dir": [1, 0, 0]},
}
FIELDS = {"label", "shape", "on", "size", "ms", "rise", "hold", "f", "T", "f0", "f1", "mean", "lo", "hi", "at", "dir",
          "axis", "mass", "seed"}
ACTIONS = ("disturb", "undisturb")
KEEP = 12  # events the frames list (the newest)
WINDOW = 0.3  # s of deviation before an event: its baseline


def _unit(v, what: str) -> np.ndarray:
    v = np.asarray(v, float)
    n = np.linalg.norm(v) if v.shape == (3,) and np.isfinite(v).all() else 0.0
    if n < 1e-9:
        raise ValueError(f"{what}: want a nonzero [x, y, z]")
    return v / n


def resolve(msg: dict, rng: np.random.Generator, radius_mm: float) -> dict:
    """The event's full fields: the preset under the command's, checked (raises: refused)."""
    kind = msg.get("kind")
    if kind not in KINDS:
        raise ValueError(f"disturb: kind {kind!r}: one of {list(KINDS)}")
    extra = {k: v for k, v in msg.items() if k not in ("type", "action", "kind")}
    if bad := set(extra) - FIELDS:
        raise ValueError(f"disturb: unknown fields {sorted(bad)}")
    ev = {**KINDS[kind], **extra, "kind": kind}
    if "seed" in ev and not (isinstance(ev["seed"], int) and 0 <= ev["seed"] < 2 ** 63):
        raise ValueError(f"seed {ev['seed']!r}: want an integer ≥ 0")
    at = ev.get("at")
    if at is not None:
        if not (isinstance(at, list) and len(at) == 2 and all(isinstance(x, (int, float)) for x in at)
                and math.hypot(*at) <= radius_mm):
            raise ValueError(f"at {at!r}: want [x, y] mm on the plate (within {radius_mm:.0f} mm)")
        ev["at"] = [float(x) for x in at]
    if kind == "weight":
        m = ev["mass"]
        if not (isinstance(m, (int, float)) and 0 <= m <= MASS_MAX):
            raise ValueError(f"weight: mass {m!r} kg, want 0–{MASS_MAX:g}")
        ev["mass"] = float(m)
        return ev
    shape, on = ev.get("shape"), ev.get("on")
    if shape not in SHAPES or on not in ON:
        raise ValueError(f"disturb: shape {shape!r} on {on!r}: one of {SHAPES} on one of {list(ON)}")
    size, top = ev.get("size"), LIMITS[shape][on]
    if not (isinstance(size, (int, float)) and math.isfinite(size) and 0 < size <= top):
        raise ValueError(f"{kind}: size {size!r}, want 0 < size ≤ {top:g} ({ON[on]}{'·s' if shape == 'tap' else ''})")
    if on == "torque":
        ax = ev.get("axis", "yaw")
        ev["axis"] = _unit(AXES[ax] if isinstance(ax, str) and ax in AXES else ax, "axis").tolist()
        ev.pop("at", None), ev.pop("dir", None)
    else:
        ev["dir"] = _unit(ev.get("dir"), "dir").tolist()
        if on == "base":
            ev.pop("at", None)
    if shape == "wind" and "seed" not in ev:
        ev["seed"] = int(rng.integers(2 ** 31))
    ev["unit"] = ON[on] + ("·s" if shape == "tap" else "")
    return ev


class Disturber:
    """One plant's disturbances: its events, their responses, the frames' view."""

    def __init__(self, plant, space=None):
        self.plant, self.space = plant, space  # space: a twin/space.py Space of its own (None: not checked)
        self.events: deque = deque(maxlen=64)
        self.n, self.t_read = 0, plant.t
        self.recent: deque = deque()  # (t, deviation) over WINDOW: the next event's baseline
        self.radius = float(plant.m.geom("plate").size[0] * 1e3)

    def __getstate__(self) -> dict:
        return {**self.__dict__, "space": None}  # the restarted process's own (host/snapshot.py)

    def start(self, msg: dict, rng: np.random.Generator, settle_ball=None) -> dict:
        """An event now (settle_ball: Balance's ball band, host/response.py)."""
        p = self.plant
        ev = resolve(msg, rng, self.radius)
        ball = p.placed
        if ev["kind"] == "weight":
            self._weight(ev)
            t1 = None
        else:
            s, k, T = series(ev["shape"], ev, p._dt)
            vec = np.array(ev["axis"] if ev["on"] == "torque" else ev["dir"])
            rows = np.zeros((len(s), 9))
            col = {"force": 0, "torque": 3, "base": 6}[ev["on"]]
            rows[:, col:col + 3] = ev["size"] * s[:, None] * vec
            at = ev.get("at") or [0.0, 0.0]
            ev["slot"] = p.ext.start(p.s, rows, k, (at[0] * 1e-3, at[1] * 1e-3, p.plate_top * 1e-3),
                                     "plate" if ev["on"] == "torque" else "world", base=ev["on"] == "base")
            ev["T"], t1 = T, p.t + T
        self.n += 1
        ev.update(id=self.n, t0=p.t, t1=t1)
        ev["response"] = Response(p.t, t1, baseline([d for _, d in self.recent]), ball, settle_ball if ball else None)
        self.events.append(ev)
        return ev

    def _weight(self, ev: dict) -> None:
        p, at = self.plant, ev["at"]
        if p.placed and ev["mass"] > 0:  # not set down on the ball
            b = p.ball_state()["pos"]
            if math.hypot(b[0] - at[0], b[1] - at[1]) < 1e3 * (p.ball.radius + 0.02):
                raise ValueError("weight: the ball is there: set it down elsewhere")
        for e in self.events:  # one weight: it replaces the last
            if e["kind"] == "weight" and e.get("off") is None:
                e["off"] = p.t
        p.ext.weight(p.m, ev["mass"], (at[0] * 1e-3, at[1] * 1e-3))
        if ev["mass"] > 0:
            ev["puck"] = {k: (v * 1e3 if k in ("radius", "height") else v) for k, v in p.ext.puck.items()}
        p._forward()

    def stop(self, eid=None) -> None:
        """Event eid ends now (None: every one, and the weight comes off)."""
        p, hit = self.plant, False
        for e in self.events:
            acting = e.get("off") is None and (e["kind"] == "weight" or p.ext.active(e["slot"]))
            if (eid is None or e["id"] == eid) and acting:
                hit = True
                e["off"] = p.t
                if e["kind"] == "weight":
                    p.ext.weight(p.m, 0.0)
                    p._forward()
                else:
                    p.ext.stop(e["slot"])
                e["response"].t1 = p.t
        if eid is not None and not hit:
            raise ValueError(f"undisturb: no event {eid!r} acting")

    def sample(self, t: float, dev, load: float, fault, ball) -> None:
        """One sample of the machine for every response not done (host/response.py)."""
        self.recent.append((t, dev))
        while self.recent and self.recent[0][0] < t - WINDOW:
            self.recent.popleft()
        for e in self.events:
            r = e["response"]
            if r.done or t < r.t0:
                continue
            ok = None
            if self.space is not None and r.wants_check(t, dev):
                ok = self.space.check(self.plant.pose(), meshes=False) is None
            r.sample(t, dev, load, fault, ball, ok)

    def frame(self) -> dict:
        """What the pages draw: the events (newest KEEP), the weight, what was applied since the last frame."""
        p = self.plant
        m = p.ext.read()
        dt = max(p.t - self.t_read, p._dt)
        self.t_read = p.t
        evs = []
        for e in list(self.events)[-KEEP:]:
            live = e.get("off") is None and (e["kind"] == "weight" or p.ext.active(e["slot"]))
            out = {k: v for k, v in e.items() if k not in ("response", "slot")}
            evs.append({**out, "live": live, "metrics": e["response"].metrics()})
        puck = next((e["puck"] for e in reversed(self.events) if e["kind"] == "weight" and e.get("off") is None
                     and "puck" in e), None)
        f = lambda v: [round(float(x), 5) for x in v]  # noqa: E731
        return {"events": evs, "weight": puck,
                "applied": {"dt": dt, "force": f(m["impulse"] / dt), "torque": f(m["angular"] / dt), "now": f(m["force"]),
                            "nowTorque": f(m["torque"]), "base": f(m["base"]), "fPeak": round(m["fPeak"], 5),
                            "mPeak": round(m["mPeak"], 5)}}


def of(live, make: bool = True) -> Disturber | None:
    """The session's Disturber for its current plant (a rebuilt machine: a new one; make False: none
    until a disturbance asks), with a motion space platform of its own (twin/space.py) in a server."""
    d = getattr(live, "disturber", None)
    if d is None or d.plant is not live.plant:
        if not make:
            return None
        d = live.disturber = Disturber(live.plant)
    if d.space is None and getattr(live, "safety", None) is not None:
        from twin.space import Space  # noqa: PLC0415 — the session's engine, built by Safety
        d.space = Space(live.safety.space.srv)
    return d


def command(live, msg: dict) -> None:
    """A page's disturb or undisturb (host/commands.py)."""
    if msg["action"] == "disturb":  # in Balance it has settled when the ball has (balance/scenarios.py)
        band = (tuple(live.spec.target), SETTLE_MM) if live.mode == "balance" else None
        of(live).start(msg, live.rng, band)
    else:
        of(live).stop(msg.get("id"))


def observe(live, load) -> dict:
    """The frame's `disturb` (host/report.py), the responses sampled: the true pose less the host's setpoint."""
    d = of(live, make=False)
    p = live.plant
    if d is None:  # nothing asked yet: what a script's push applies, all the same
        m = p.ext.read()
        return {"events": [], "weight": None, "applied": {"dt": None, "force": m["force"].tolist(), "now": m["force"].tolist()}}
    st = live.runner.machine.status()
    ball = p.ball_state()["pos"][:2] if p.placed else None
    d.sample(p.t, p.pose() - live.host.setpoint, float(max(load)), st.fault, ball)
    return d.frame()


def hello() -> dict:
    return {"kinds": KINDS, "limits": LIMITS, "massMax": MASS_MAX, "axes": list(AXES)}
