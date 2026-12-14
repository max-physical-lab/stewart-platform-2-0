"""The plate IMU's still window: one read at rest, taken only when nothing else owns the plate. Shared by the IMU tilt watch
(host/calrun/tiltwatch.py), the camera claim's IMU denial (host/calrun/slipguard.py) and the IMU whole-turn judge (host/served/realturn.py).

The ESP's stream is shared, not owned by the reader (#1065): one a recording keeps open for the whole powered time is listened to and left as it is
(host/calrun/imuwindow.py); only with none running and none held does the reader turn one on and off, under the stream's gate (#541). Whether one is
held is the recordings' word (`realesp.stream_state`: the hold, then the samples), not the samples alone: an owner whose samples stall is still the owner.

A window is refused, not guessed: `due` names the plate's owner, `still_read` the gate's or the crank's."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np

from host.cal import imucal
from host.calrun import imuturn, slipsolve
from host.calrun.calreads import store
from host.machine import realesp
from host.session.basicmodes import Hold

STILL_DEG = 0.1  # crank deg: the reads may not move more than this across the window
REUSE_S = 2 * realesp.STREAM_LIVE_S  # s: one window also answers a claim made just after it at the same reads (REAL 12-13: tripped on it)


def at_rest(s: Any) -> bool:
    """The host drives nothing: it holds. Said by what the host does, not by the mode's name: a finished move's hold keeps the label `move`, and holding
    is how every piece of work ends (#1084: the tilt watch never looked at a powered plate). A hold still slowing (its Brake) is `still_read`'s to refuse."""
    return isinstance(s.host.mode, Hold)


def due(live: Any, st: Any) -> str | None:
    """Why a read cannot be taken now (None: it can): the plate is driven or faulted, there is no ESP, or a stream's tail (a recording holds the stream
    and it is not delivering, or one ended or stalled within STREAM_LIVE_S: nothing to listen to, nothing to send over it). A stream that is flowing is
    no reason: it is read as it is (#1065: with the recording's open for the whole powered time, the window was refused on it every time)."""
    s = live.session
    if not at_rest(s):
        return f"busy: {s.mode}"
    if st.fault:
        return f"fault: {st.fault}"
    state = realesp.stream_state(s.machine)
    if state is None:
        return "no ESP"
    return "stream" if state == realesp.TAIL else None


def still_read(s: Any, st: Any, read: Callable[[Callable[[], None]], Any]) -> tuple[Any, np.ndarray] | str:
    """Run `read(between)` inside the stillness check, and inside the stream gate when no stream is running or held: (what `read` returned, the crank's
    pose after it), or why none was to be had ("no ESP"; "stream": a changeover holds the gate, or a stream is held or just ended and is not flowing;
    "moved"). `between` is called after each read of the stream, so a move and back inside the window is seen (#541); the crank must stay within
    STILL_DEG over all of it. A stream that is flowing is listened to by `read` (host/calrun/imuwindow.py) and changed in no way, so there is nothing
    to guard."""
    q0 = np.asarray(st.q, float) + s.calib.zero_error
    qs = [q0]
    state = realesp.stream_state(s.machine)
    if state is None:
        return "no ESP"
    if state == realesp.TAIL:
        return "stream"  # (a stalled or ended stream: the next look asks again, as a claim's window is reused meanwhile)
    gate = (
        realesp.stream_gate(s.machine) if state == realesp.OFF else None
    )  # (a recording that begins inside this read waits for it: host/served/recimu.py, #541)
    if gate is not None and not gate.acquire(blocking=False):
        return "stream"
    try:
        out = read(lambda: qs.append(np.asarray(s.machine.status().q, float) + s.calib.zero_error))
    finally:
        if gate is not None:
            gate.release()
    q1 = np.asarray(s.machine.status().q, float) + s.calib.zero_error
    qs.append(q1)
    if np.degrees(np.nanmax(np.abs(np.array(qs) - q0), initial=0.0)) > STILL_DEG:  # (a leg with no read is not one that moved)
        return "moved"
    return out, q1


def gravity_window(s: Any, st: Any) -> tuple | str:
    """One gravity window at rest at `st`'s reads: (imu calibration, the calibrated reads after it, gravity), or why none was to be had ("stream": a
    changeover of the stream holds its gate; "no ESP"; "moved": a crank moved in the window)."""
    cal = imucal.of(store(s).read())
    got = still_read(s, st, lambda between: imuturn.gravity(s.machine, cal, between))
    if isinstance(got, str):
        return got
    f, q1 = got
    return cal, q1, f


def rest_tilt(s: Any) -> float | None:
    """deg between the plate IMU's vertical and the FK of the calibrated reads, one window at rest (inf: the reads close no pose); None: no window."""
    held = gravity_window(s, s.machine.status())
    if isinstance(held, str):
        return None
    cal, q1, f = held
    return slipsolve.tilt_rms(s.host.cad, cal, [slipsolve.Obs.of(cal, q1, f)])  # (on the CAD legs, as the IMU's fit: #941)
