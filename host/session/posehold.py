"""Where each dwell of a waypoints script (hwc.serve.routines.shape.waypoints: a move to each pose, then a hold) is in script time, so a recording can mark
the frames of each hold."""

from __future__ import annotations


def windows(n: int, dwell: float, move: float) -> list[tuple[float, float]]:
    """(start, end) s in script time of each pose's dwell: after its move, before the next one starts."""
    seg = move + dwell
    return [(k * seg + move, (k + 1) * seg) for k in range(n)]
