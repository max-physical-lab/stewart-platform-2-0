"""The three things a hand does to the machine from outside (host/world/disturb.py): drag, rotate, hit.

    {type: sim, action: disturb, kind: drag | rotate | hit, target?: plate | ball, size?, point?, dir?}

- hit: an impulse, `size` N·s (a half sine over TAP_MS on the plate, at `point` [x, y] mm in the plate's frame, along
  `dir`, world; on the ball a kick: its velocity changes by size/mass).
- drag: a sustained force, held while the hand holds it: the event starts at nothing, then `{action: stream, vec}`
  sets its level now (N, world, along `vec`); on the plate at `point`, or on the ball's centre (target ball).
- rotate: a sustained torque about the plate's z: the same stream, `vec` = [0, 0, N·m] (the plate only).
A stream ends when the hand lets go (`{action: stream, end: true}`) or goes quiet for TTL s: nothing outlasts a hand.
The caps are verified margins of the stability battery (reports/baseline/battery: an edge tap 2.69 N·s, a side push
135 N, a yaw tap 0.905 N·m·s), kept under; the ball's are per ball (host/world/ballcaps.py).
"""

from __future__ import annotations

import math

import numpy as np

from host.base.refused import Refused, is_number  # the one refusal (host/base/refused.py)

KINDS = ("drag", "rotate", "hit")
TARGETS = ("plate", "ball")
FIELDS = {"kind", "target", "size", "point", "dir"}
STREAM = {"force": 60.0, "torque": 3.0}  # N, N·m: a streamed level's cap
HIT = {"force": 2.5}  # N·s: a hit's cap (the ball's: host/world/ballcaps.py)
TTL = 1.0  # s of simulated time: a stream the page stopped feeding ends
TAP_MS = 2.0  # ms: a hit on the plate lasts this long
UNIT = {"force": "N", "torque": "N·m", "ball": "N"}
DIR = {"drag": [1, 0, 0], "hit": [0, 0, -1]}  # the default direction: a hit comes down onto the plate


def tap(dt: float) -> tuple[np.ndarray, float]:
    """(a half sine over TAP_MS with Σ s·dt = 1 exactly, its duration s): the magnitude is the impulse."""
    n = max(1, round(TAP_MS * 1e-3 / dt))
    s = np.sin(np.pi * (np.arange(n) + 0.5) / n)
    return s / (s.sum() * dt), n * dt


def _unit(v, what: str) -> list[float]:
    ok = isinstance(v, (list, tuple)) and len(v) == 3 and all(map(is_number, v))
    n = float(np.linalg.norm(v)) if ok else 0.0
    if n < 1e-9:
        raise ValueError(f"{what} {v!r}: want a nonzero [x, y, z]")
    return (np.asarray(v, float) / n).tolist()


def _kind_on(ex: dict) -> tuple[str, str]:
    """(kind, what it acts on: force | torque | ball) of a command's fields, checked."""
    kind, target = ex.get("kind"), ex.get("target", "plate")
    if kind not in KINDS:
        raise ValueError(f"disturb: kind {kind!r}: one of {list(KINDS)}")
    if target not in TARGETS or (kind == "rotate" and target != "plate"):
        raise ValueError(
            f"disturb: {kind} on {target!r}: " + ("the plate only" if kind == "rotate" else f"one of {list(TARGETS)}")
        )
    return kind, "torque" if kind == "rotate" else "ball" if target == "ball" else "force"


def _size(kind: str, ex: dict) -> float:
    """A hit's impulse (> 0); a stream's size is nothing (it starts at nothing, its level is streamed)."""
    if kind != "hit":
        if "size" in ex:
            raise ValueError(f"{kind}: no size: the level is streamed (sim stream vec)")
        return 0.0
    if not (is_number(ex.get("size")) and ex["size"] > 0):
        raise ValueError(f"hit: size {ex.get('size')!r}, want a number > 0 (N·s)")
    return float(ex["size"])


def _point(on: str, kind: str, ex: dict, radius_mm: float) -> list[float] | None:
    """The point on the plate a force acts at (mm), checked; none for a torque or the ball."""
    if on != "force":
        if "point" in ex:
            raise ValueError(f"{kind}: no point (it acts on the {'ball' if on == 'ball' else 'plate as a whole'})")
        return None
    at = ex.get("point", [0, 0])
    if not (isinstance(at, list) and len(at) == 2 and all(map(is_number, at)) and math.hypot(*at) <= radius_mm):
        raise ValueError(f"point {at!r}: want [x, y] mm on the plate (within {radius_mm:.0f} mm)")
    return [float(x) for x in at]


def resolve(msg: dict, radius_mm: float) -> dict:
    """The event's fields from a command's, checked (raises: refused, nothing changed)."""
    ex = {k: v for k, v in msg.items() if k not in ("type", "action")}
    if bad := set(ex) - FIELDS:
        raise ValueError(f"disturb: unknown fields {sorted(bad)}")
    kind, on = _kind_on(ex)
    ev: dict = {"kind": kind, "on": on, "unit": UNIT[on] + ("·s" if kind == "hit" else ""), "size": _size(kind, ex)}
    if on == "torque":
        ev["axis"] = [0.0, 0.0, 1.0]
    else:
        ev["dir"] = _unit(ex.get("dir", DIR.get(kind, [1, 0, 0])), "dir")
    if (at := _point(on, kind, ex, radius_mm)) is not None:
        ev["at"] = at
    return ev


def check_hit(ev: dict, top: float) -> None:
    """Refuses a hit whose impulse passes its cap (`top`: the plate's HIT, or the ball's, host/world/ballcaps.py)."""
    if ev["size"] > top:
        raise Refused(f"hit: {ev['size']:.3g} {ev['unit']} passes the limit {top:g} {ev['unit']}")


def phrase(ev: dict) -> str:
    """'Hit 0.04 N·s @ (30, −12)', 'Drag 12 N @ (0, 0)', 'Rotate 1.2 N·m': the event in the shared words."""
    s = f"{ev['kind'].capitalize()} {ev['size']:.3g} {ev['unit']}"
    if ev["on"] == "force":
        s += f" @ ({ev['at'][0]:.0f}, {ev['at'][1]:.0f})"
    return s.replace("-", "−")
