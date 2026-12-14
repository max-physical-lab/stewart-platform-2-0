"""The plate IMU's still window: one read at rest, taken only when nothing else owns the plate or the ESP's stream. Shared by the IMU tilt watch
(host/calrun/tiltwatch.py), the camera claim's IMU denial (host/calrun/slipguard.py) and the IMU whole-turn judge (host/served/realturn.py).

A window is refused, not guessed: `due` names the owner, `still_read` the stream's or the crank's."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any

import numpy as np

from host.cal import imucal
from host.calrun import imuturn, slipsolve
from host.calrun.calreads import store
from host.machine import realesp

STILL_DEG = 0.1  # crank deg: the reads may not move more than this across the window
REUSE_S = 2 * realesp.STREAM_LIVE_S  # s: one window also answers a claim made just after it at the same reads (REAL 12-13: tripped on it)


def due(live: Any, st: Any) -> str | None:
    """Why a read cannot be taken now (None: it can): the plate or the ESP's stream belongs to something else."""
    s = live.session
    if s.mode != "idle" or st.fault:
        return f"busy: {s.mode}" if s.mode != "idle" else f"fault: {st.fault}"
    on = realesp.streaming(s.machine)
    if on is not False:
        return "no ESP" if on is None else "stream"
    return None


def still_read(s: Any, st: Any, read: Callable[[Callable[[], None]], Any]) -> tuple[Any, np.ndarray] | str:
    """Run `read(between)` inside the stream gate and the stillness check: (what `read` returned, the crank's pose after it), or why none was to be
    had. `between` is called after each read of the stream, so a move and back inside the window is seen (#541); the crank must stay within
    STILL_DEG over all of it."""
    q0 = np.asarray(st.q, float) + s.calib.zero_error
    qs = [q0]
    gate = realesp.stream_gate(s.machine)  # (a recording that begins inside this read waits for it: host/served/recimu.py, #541)
    if gate is not None and not gate.acquire(blocking=False):
        return "stream"
    try:
        if (on := realesp.streaming(s.machine)) is not False:  # (asked again under the gate: one may have begun since)
            return "no ESP" if on is None else "stream"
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
    """One gravity window at rest at `st`'s reads: (imu calibration, the calibrated reads after it, gravity), or why none was to be had ("stream": the
    ESP's stream is someone else's; "no ESP"; "moved": a crank moved in the window)."""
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
    return slipsolve.tilt_rms(s.host.ik, cal, [slipsolve.Obs.of(cal, q1, f)])
