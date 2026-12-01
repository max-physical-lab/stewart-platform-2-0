"""The kinds of disturbance the world offers (host/world/disturb.py) and the check
of a command's fields: a time shape (host/world/profiles.py: tap, push, sine,
chirp, wind) × what it acts on — `force` (N, at a point on the plate top
`at` [x, y] mm in the plate's frame, along `dir`, world), `torque` (N·m, a
pure couple about `axis`: roll | pitch | yaw or a vector, the plate's frame)
or `base` (m/s², the table's acceleration along `dir`, world: plant/external.py's gravity) — with `size` its magnitude (a tap's: the impulse,
N·s, N·m·s, m/s); or a `weight`, a steel puck of `mass` kg standing on the
plate at `at`. KINDS are the presets the pages offer; a command may override
any of FIELDS. Every profile's peak is held to LIMITS (a wild drag must not
throw the plant into the next room; a tap's limit is its impulse).
"""

from __future__ import annotations

import math

import numpy as np

from host.world.primitive import STREAM  # the gestures' held and streamed cap, one definition (host/world/primitive.py)
from host.world.profiles import OPEN, SHAPES
from host.base.refused import Refused  # the one refusal (host/base/refused.py)
from host.base.refused import is_number

ON = {"force": "N", "torque": "N·m", "base": "m/s²", "ball": "N"}  # ball: a force on the ball's center (the world's hand)
# past where the machine fails (the stall trip: Stream at home, 2026-10-19 on felix — a side tap 5 N·s, an
# edge tap 20, a side push 200 N, a step load at 110 mm 200 N, a yaw tap 1 N·m·s), so a ladder finds its failure
LIMITS = {"tap": {"force": 20.0, "torque": 2.0, "base": 2.0}, "push": {"force": 300.0, "torque": 30.0, "base": 50.0}}
for _s in ("sine", "chirp", "wind"):
    LIMITS[_s] = LIMITS["push"]
# the gestures' own (host/world/primitive.py STREAM, HIT): under the battery's verified margins; the ball's are per ball
# (host/world/ballcaps.py: a wind is a fraction of the ball's weight, a kick its speed × its mass), none here
LIMITS["hold"] = LIMITS["stream"] = dict(STREAM)
MASS_MAX = 10.0  # kg (4 kg at 60 mm: a third of the drives' torque)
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
    "chirp": {"label": "Chirp 0.5–100 Hz", "shape": "chirp", "on": "force", "size": 1.0, "f0": 0.5, "f1": 100.0, "T": 20.0,
              "at": [0, 0], "dir": [0, 0, -1]},
    "wind": {"label": "Wind", "shape": "wind", "on": "force", "size": 0.5, "mean": 2.0, "lo": 0.2, "hi": 6.0, "T": 10.0,
             "at": [0, 0], "dir": [1, 0, 0]},
    "twist": {"label": "Twist", "shape": "tap", "on": "torque", "size": 0.01, "ms": 5.0, "axis": "yaw"},
    "shake": {"label": "Table shake", "shape": "sine", "on": "base", "size": 2.0, "f": 3.0, "T": 4.0, "dir": [1, 0, 0]},
}
GESTURES = {  # the primitive's own recipes (host/world/primitive.py): not offered as presets, not the battery's
    "press": {"label": "Held push", "shape": "hold", "on": "force", "size": 4.0, "rise": 0.15, "at": [0, 0], "dir": [1, 0, 0]},
    "drag": {"label": "Dragged push", "shape": "stream", "on": "force", "size": 1.0, "at": [0, 0], "dir": [1, 0, 0]},
}
ALL = {**KINDS, **GESTURES}
# the shapes a hand leaves acting until its ✕ ends them (the page's pins)
STAYS = ("hold", "sine", "chirp")
# the dock's kinds and the preset each one opens (KINDS or GESTURES above)
DOCK = {"hit": "tap", "hold": "press", "sine": "sine", "wind": "wind"}
FIELDS = {"shape", "on", "size", "ms", "rise", "hold", "f", "T", "f0", "f1", "mean", "lo", "hi", "at", "dir", "axis",
          "mass", "seed"}




def _unit(v, what: str) -> np.ndarray:
    ok = isinstance(v, (list, tuple)) and len(v) == 3 and all(map(is_number, v))
    n = float(np.linalg.norm(v)) if ok else 0.0
    if n < 1e-9:
        raise ValueError(f"{what} {v!r}: want a nonzero [x, y, z]")
    return np.asarray(v, float) / n


def resolve(msg: dict, rng: np.random.Generator, radius_mm: float) -> dict:
    """The event's fields: the preset under the command's, checked (raises: refused)."""
    kind = msg.get("kind")
    if kind not in ALL:
        raise ValueError(f"disturb: kind {kind!r}: one of {list(KINDS)}")
    extra = {k: v for k, v in msg.items() if k not in ("type", "action", "kind")}
    if bad := set(extra) - FIELDS:
        raise ValueError(f"disturb: unknown fields {sorted(bad)}")
    ev = {**ALL[kind], **extra, "kind": kind}
    if "seed" in ev and not (isinstance(ev["seed"], int) and not isinstance(ev["seed"], bool) and 0 <= ev["seed"] < 2 ** 63):
        raise ValueError(f"seed {ev['seed']!r}: want an integer ≥ 0")
    if "at" in ev:
        at = ev["at"]
        if not (isinstance(at, list) and len(at) == 2 and all(map(is_number, at)) and math.hypot(*at) <= radius_mm):
            raise ValueError(f"at {at!r}: want [x, y] mm on the plate (within {radius_mm:.0f} mm)")
        ev["at"] = [float(x) for x in at]
    if kind == "weight":
        if not (is_number(ev["mass"]) and 0 <= ev["mass"] <= MASS_MAX):
            raise Refused(f"weight: mass {ev['mass']!r} kg, want 0–{MASS_MAX:g}")
        ev["mass"] = float(ev["mass"])
        return ev
    shape, on = ev.get("shape"), ev.get("on")
    if shape not in SHAPES or on not in ON:
        raise ValueError(f"disturb: shape {shape!r} on {on!r}: one of {SHAPES} on one of {list(ON)}")
    if not (is_number(ev.get("size")) and ev["size"] > 0):
        raise ValueError(f"{kind}: size {ev.get('size')!r}, want a number > 0")
    if on == "torque":
        ax = ev.get("axis", "yaw")
        ev["axis"] = _unit(AXES[ax] if isinstance(ax, str) and ax in AXES else ax, "axis").tolist()
        ev.pop("at", None)
        ev.pop("dir", None)
    elif on == "ball":
        if shape not in ("tap", "push", "hold", "stream"):
            raise Refused(f"{kind}: {shape} on the ball: want a tap (kick), push, hold or stream")
        ev["dir"] = _unit(ev.get("dir"), "dir").tolist()
        ev.pop("at", None)
    else:
        ev["dir"] = _unit(ev.get("dir"), "dir").tolist()
        if on == "base":
            ev.pop("at", None)
    if shape == "wind" and "seed" not in ev:
        ev["seed"] = int(rng.integers(2 ** 31))
    ev["unit"] = ON[on] + ("·s" if shape == "tap" else "")
    if shape in OPEN:
        ev["open"] = True
    return ev


def check_peak(ev: dict, s: np.ndarray, top: float | None = None) -> None:
    """Refuses a profile whose peak (size × max |s|; a tap's impulse) passes LIMITS (`top`: the limit for it, where it
    is not the table's: a force on the ball, host/world/ballcaps.py)."""
    top = LIMITS[ev["shape"]][ev["on"]] if top is None else top
    peak = ev["size"] if ev["shape"] == "tap" else ev["size"] * float(np.abs(s).max())
    if peak > top:
        unit = ev["unit"]
        raise Refused(f"{ev['kind']}: its peak {peak:.3g} {unit} passes the limit {top:g} {unit}")
