"""Deciding part pairs (design/method/pairs.mjs, ported; the funnel's proxy
level): a mesh stop's pair of parts, by name without the leg (legs/leg_i/…,
…@leg_i frame sectors) and without a copy number (wall_0…2, screw_0…3), so
one pair stands for the same feature on every leg and every copy."""

from __future__ import annotations

import re


def strip(n: str) -> str:
    return re.sub(r"_\d+$", "", re.sub(r"@leg\d+$", "", re.sub(r"^legs/leg_\d+/", "", n)))


def pair_of(stop) -> list | None:
    """[a, b, kind] (a <= b) of a collision or clearance stop, else None (IK-side)."""
    if not stop or stop.get("type") not in ("collision", "clearance") or not stop.get("a") or not stop.get("b"):
        return None
    a, b = sorted([strip(stop["a"]), strip(stop["b"])])
    return [a, b, stop.get("kind")]
