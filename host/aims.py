"""The aims of Return and Rally (their set-ups): the defaults, the ranges, and the check a page's message passes (08 §P5.5, the
real machine's `aim`). Pure: the modes and the sessions keep the values; this module only says what a message may set.

The rally's `offset` is the simulated world's own (how far the wall stands from the taped distance): a real machine's rally
refuses it, since its wall is where it stands (`offset_allowed=False`)."""

from __future__ import annotations

import math

RETURN_AIM = {"distance": 1000.0, "azimuth": 180.0, "height": 0.0}  # mm, deg, mm: Return's target at start (host/returner.py)
RETURN_RANGE = {"distance": (0.0, 5000.0), "azimuth": (-360.0, 360.0), "height": (-300.0, 3000.0)}
RALLY_AIM = {"distance": 300.0, "azimuth": 270.0, "height": 800.0, "offset": 0.0}  # mm, deg, mm, mm (docs/rally.md §3)
RALLY_RANGE = {"distance": (250.0, 600.0), "azimuth": (-360.0, 360.0), "height": (400.0, 1500.0), "offset": (-20.0, 20.0)}


def _number(who: str, name: str, x, lo: float, hi: float) -> float:
    if not isinstance(x, (int, float)) or isinstance(x, bool) or not (math.isfinite(x) and lo <= x <= hi):
        raise ValueError(f"{who}: {name} {x!r}: a number in [{lo:g}, {hi:g}]")
    return float(x)


def return_aim(old: dict, msg: dict) -> dict:
    """`old` with the keys `msg` sets, each checked (ValueError: nothing is changed; the caller keeps `old`)."""
    new = dict(old)
    for k, (lo, hi) in RETURN_RANGE.items():
        if k in msg:
            new[k] = _number("return", k, msg[k], lo, hi)
    return new


def rally_aim(old: dict, msg: dict, *, offset_allowed: bool = True) -> dict:
    """`old` with the keys `msg` sets, each checked; `offset` only where the simulated world may set it."""
    if "offset" in msg and not offset_allowed:
        raise ValueError("rally: offset is the simulated world's: a real machine's wall is where it stands")
    new = dict(old)
    for k, (lo, hi) in RALLY_RANGE.items():
        if k in msg:
            new[k] = _number("rally", k, msg[k], lo, hi)
    return new
