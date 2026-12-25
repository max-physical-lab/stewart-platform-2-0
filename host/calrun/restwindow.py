"""The plate IMU's still window: one read at rest, taken only when nothing else owns the plate (the IMU tilt watch, host/calrun/tiltwatch.py).
A window is refused, not guessed: `due` names the plate's owner, `still_read` the crank's move."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np

from host.machine import espaux
from host.session.basicmodes import at_rest

STILL_DEG = 0.1  # crank deg: the reads may not move more than this across the window


def due(live: Any, st: Any) -> str | None:
    """Why a read cannot be taken now (None: it can): the plate is driven or faulted, or the ESP sends no samples."""
    s = live.session
    if not at_rest(s):
        return f"busy: {s.mode}"
    if st.fault:
        return f"fault: {st.fault}"
    return None if espaux.flowing(s.machine) else "no IMU samples"


def still_read(s: Any, st: Any, read: Callable[[Callable[[], None]], Any]) -> tuple[Any, np.ndarray] | str:
    """Run `read(between)` inside the stillness check: (what `read` returned, the crank's pose after it), or "moved". `between` is called after each
    read of the stream, so a move and back inside the window is seen (#541); the crank must stay within STILL_DEG over all of it."""
    q0 = np.asarray(st.q, float) + s.calib.zero_error
    qs = [q0]
    out = read(lambda: qs.append(np.asarray(s.machine.status().q, float) + s.calib.zero_error))
    q1 = np.asarray(s.machine.status().q, float) + s.calib.zero_error
    qs.append(q1)
    if (
        np.degrees(np.nanmax(np.abs(np.array(qs) - q0), initial=0.0)) > STILL_DEG
    ):  # (a leg with no read is not one that moved)
        return "moved"
    return out, q1
