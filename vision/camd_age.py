"""camd's frame-age statistics: the ages kept at detection and the bound a safety cap may use from them.

Owns the (age ms, stamp) deque Camd fills per detected frame: `note` appends one frame (from its capture
stamp when the driver stamps it, else from its receipt), `frame_age` summarises the kept window and bounds
it from a camera's info (fps, uvc exposure). The pure helpers take the kept ages, or the stamp values, directly.
"""

from __future__ import annotations

import threading
from collections import deque

import numpy as np

from .source import Grab

AGE_KEEP = (
    900  # frame ages kept for health()'s frame_age_ms summary (≈15 s at 60 fps): the p99 needs a window, not a run
)


def frame_age_summary(ages: deque[tuple[float, str]]) -> dict:
    """p50, p99 and max of the kept frame ages (ms), and which stamp they came from: "driver", "host", or "mixed"; all None
    while nothing has been detected. The p99 feeds the recovery's speed cap (E / T_detect, T_detect = K/fps + camera latency)."""
    if not ages:
        return {"n": 0, "p50": None, "p99": None, "max": None, "stamp": None}
    ms = np.array([a for a, _ in ages])
    kinds = {s for _, s in ages}
    return {
        "n": len(ms),
        "p50": round(float(np.percentile(ms, 50)), 2),
        "p99": round(float(np.percentile(ms, 99)), 2),
        "max": round(float(ms.max()), 2),
        "stamp": kinds.pop() if len(kinds) == 1 else "mixed",
    }


def frame_age_bound(
    stamp: str | None,
    max_ms: float | None,
    exposure_ms: float | None,
    interval_ms: float | None,
    buffer_ms: float | None = None,
) -> dict:
    """The bound a safety cap may use (zero-recovery's E / T_detect). A "driver" stamp is the capture itself: its window max is the
    upper bound. Anything else (host receipt, or mixed) misses the exposure, the readout, the transfer and the driver's buffering:
    the receipt age is only a lower bound, and an upper bound needs all four. The buffering is measured nowhere on the host-stamp
    path, so until it is, the host upper bound stays None
    and the cap stays closed. Allowance: exposure_ms (camera_params) + one frame interval (profile fps) + buffer_ms (None: unmeasured)."""
    if max_ms is None:
        return {"lower_bound_ms": None, "upper_bound_ms": None, "bound_basis": None}
    if stamp == "driver":
        return {"lower_bound_ms": None, "upper_bound_ms": max_ms, "bound_basis": "driver stamp: window max"}
    allowance = (
        None
        if exposure_ms is None or interval_ms is None or buffer_ms is None
        else exposure_ms + interval_ms + buffer_ms
    )
    return {
        "lower_bound_ms": max_ms,
        "upper_bound_ms": None if allowance is None else round(max_ms + allowance, 2),
        "bound_basis": "host stamp: receipt max + exposure + frame interval + buffering"
        if allowance is not None
        else None,
        "allowance_ms": {"exposure_ms": exposure_ms, "frame_ms": interval_ms, "buffering_ms": buffer_ms},
    }


class FrameAgeTracker:
    """The kept frame ages and their lock: Camd notes each detected frame and reads the summary for health()."""

    def __init__(self, keep: int = AGE_KEEP):
        self.ages: deque[tuple[float, str]] = deque(maxlen=keep)
        self.lock = threading.Lock()

    def note(self, g: Grab, now: float) -> tuple[float | None, str]:
        """The frame's age at detection, from its capture when the driver stamps it (`stamp` "driver"), else from its receipt
        ("host": the age then misses the exposure, which ident/camlatency measures). Returns the row's (cap, stamp)."""
        stamp = "driver" if g.t_capture is not None else "host"
        origin = g.t_capture if g.t_capture is not None else g.t_recv
        with self.lock:
            self.ages.append(((now - origin) * 1e3, stamp))
        return g.t_capture, stamp

    def frame_age(self, info: dict) -> dict:
        """frame_age_ms for health(): the age summary and its bound, from a camera's info (fps, uvc exposure)."""
        with self.lock:
            age = frame_age_summary(self.ages)
        fps = info.get("fps")
        params = info.get("uvc") or {}
        bound = frame_age_bound(age["stamp"], age["max"], params.get("exposure_ms"), 1e3 / float(fps) if fps else None)
        return age | bound
