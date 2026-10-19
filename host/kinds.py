"""The kinds of disturbance the world offers (host/disturb.py) and the check
of a command's fields: a time shape (host/profiles.py: tap, push, sine,
chirp, wind) × what it acts on — `force` (N, at a point on the plate top
`at` [x, y] mm in the plate's frame, along `dir`, world), `torque` (N·m, a
pure couple about `axis`: roll | pitch | yaw or a vector, the plate's frame)
or `base` (m/s², the table's acceleration along `dir`, world: balance/
external.py's gravity) — with `size` its magnitude (a tap's: the impulse,
N·s, N·m·s, m/s); or a `weight`, a steel puck of `mass` kg standing on the
plate at `at`. KINDS are the presets the pages offer; a command may override
any of FIELDS. Every profile's peak is held to LIMITS (a wild drag must not
throw the plant into the next room; a tap's limit is its impulse).
"""

from __future__ import annotations

import math

import numpy as np

from .profiles import SHAPES

ON = {"force": "N", "torque": "N·m", "base": "m/s²"}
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
FIELDS = {"shape", "on", "size", "ms", "rise", "hold", "f", "T", "f0", "f1", "mean", "lo", "hi", "at", "dir", "axis",
          "mass", "seed"}


def _num(x) -> bool:
    return isinstance(x, (int, float)) and not isinstance(x, bool) and math.isfinite(x)


def _unit(v, what: str) -> np.ndarray:
    ok = isinstance(v, (list, tuple)) and len(v) == 3 and all(map(_num, v))
    n = float(np.linalg.norm(v)) if ok else 0.0
    if n < 1e-9:
        raise ValueError(f"{what} {v!r}: want a nonzero [x, y, z]")
    return np.asarray(v, float) / n


def resolve(msg: dict, rng: np.random.Generator, radius_mm: float) -> dict:
    """The event's fields: the preset under the command's, checked (raises: refused)."""
    kind = msg.get("kind")
    if kind not in KINDS:
        raise ValueError(f"disturb: kind {kind!r}: one of {list(KINDS)}")
    extra = {k: v for k, v in msg.items() if k not in ("type", "action", "kind")}
    if bad := set(extra) - FIELDS:
        raise ValueError(f"disturb: unknown fields {sorted(bad)}")
    ev = {**KINDS[kind], **extra, "kind": kind}
    if "seed" in ev and not (isinstance(ev["seed"], int) and not isinstance(ev["seed"], bool) and 0 <= ev["seed"] < 2 ** 63):
        raise ValueError(f"seed {ev['seed']!r}: want an integer ≥ 0")
    if "at" in ev:
        at = ev["at"]
        if not (isinstance(at, list) and len(at) == 2 and all(map(_num, at)) and math.hypot(*at) <= radius_mm):
            raise ValueError(f"at {at!r}: want [x, y] mm on the plate (within {radius_mm:.0f} mm)")
        ev["at"] = [float(x) for x in at]
    if kind == "weight":
        if not (_num(ev["mass"]) and 0 <= ev["mass"] <= MASS_MAX):
            raise ValueError(f"weight: mass {ev['mass']!r} kg, want 0–{MASS_MAX:g}")
        ev["mass"] = float(ev["mass"])
        return ev
    shape, on = ev.get("shape"), ev.get("on")
    if shape not in SHAPES or on not in ON:
        raise ValueError(f"disturb: shape {shape!r} on {on!r}: one of {SHAPES} on one of {list(ON)}")
    if not (_num(ev.get("size")) and ev["size"] > 0):
        raise ValueError(f"{kind}: size {ev.get('size')!r}, want a number > 0")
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


def check_peak(ev: dict, s: np.ndarray) -> None:
    """Refuses a profile whose peak (size × max |s|; a tap's impulse) passes LIMITS."""
    top = LIMITS[ev["shape"]][ev["on"]]
    peak = ev["size"] if ev["shape"] == "tap" else ev["size"] * float(np.abs(s).max())
    if peak > top:
        unit = ev["unit"]
        raise ValueError(f"{ev['kind']}: its peak {peak:.3g} {unit} passes the limit {top:g} {unit}")
