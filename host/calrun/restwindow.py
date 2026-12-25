"""The plate IMU's still window: one read at rest, taken only when nothing else owns the plate (the IMU tilt watch,
host/calrun/tiltwatch.py).

The ESP's stream is shared, not owned by the reader (#1065): one a recording keeps open for the whole powered time is listened to and left as it is
(host/calrun/imuwindow.py); with none running and none held the reader takes the share's hold for the window and gives it back after
(`espaux.window_hold`: the one owner that turns the stream on and off, its changeovers serialized by the stream's gate). A changeover already in
progress at the window's start (the gate held) refuses the window (#541). Whether one is
held is the recordings' word (`espaux.stream_state`: the hold, then the samples), not the samples alone: an owner whose samples stall is still the owner.

A window is refused, not guessed: `due` names the plate's owner, `still_read` the gate's or the crank's."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np

from host.machine import espaux
from host.session.basicmodes import at_rest

STILL_DEG = 0.1  # crank deg: the reads may not move more than this across the window


def due(live: Any, st: Any) -> str | None:
    """Why a read cannot be taken now (None: it can): the plate is driven or faulted, there is no ESP, or a stream's tail (a recording holds the stream
    and it is not delivering, or one ended or stalled within STREAM_LIVE_S: nothing to listen to, nothing to send over it). A stream that is flowing is
    no reason: it is read as it is (#1065: with the recording's open for the whole powered time, the window was refused on it every time)."""
    s = live.session
    if not at_rest(s):
        return f"busy: {s.mode}"
    if st.fault:
        return f"fault: {st.fault}"
    state = espaux.stream_state(s.machine)
    if state is None:
        return "no ESP"
    return "stream" if state == espaux.TAIL else None


def still_read(s: Any, st: Any, read: Callable[[Callable[[], None]], Any]) -> tuple[Any, np.ndarray] | str:
    """Run `read(between)` inside the stillness check: (what `read` returned, the crank's
    pose after it), or why none was to be had ("no ESP": no ESP link, or a G474 that says it has no ESP behind it; "stream": a changeover holds the gate at the window's start, or a stream is held or just ended and is not flowing;
    "moved"). `between` is called after each read of the stream, so a move and back inside the window is seen (#541); the crank must stay within
    STILL_DEG over all of it. A stream that is flowing is listened to by `read` (host/calrun/imuwindow.py) and changed in no way; with none running
    the read takes the share's hold (`espaux.window_hold`), whose own changeovers the gate serializes — the gate is not held over the read, so a
    recording that begins inside the window shares the stream instead of waiting for its end."""
    q0 = np.asarray(st.q, float) + s.calib.zero_error
    qs = [q0]
    state = espaux.stream_state(s.machine)
    if state is None:
        return "no ESP"
    if state == espaux.TAIL:
        return "stream"  # (a stalled or ended stream: the next look asks again)
    gate = espaux.stream_gate(s.machine) if state == espaux.OFF else None
    if gate is not None and gate.locked():
        return "stream"  # (a changeover is in progress at the window's start: the next look asks again, #541)
    try:
        out = read(lambda: qs.append(np.asarray(s.machine.status().q, float) + s.calib.zero_error))
    except espaux.NoEsp:
        return "no ESP"  # (a G474 with no ESP behind it refuses the first line in its own words: the link has no other sign of it, #1295)
    q1 = np.asarray(s.machine.status().q, float) + s.calib.zero_error
    qs.append(q1)
    if (
        np.degrees(np.nanmax(np.abs(np.array(qs) - q0), initial=0.0)) > STILL_DEG
    ):  # (a leg with no read is not one that moved)
        return "moved"
    return out, q1
