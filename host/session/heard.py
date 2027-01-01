"""The setpoints the platform was given, each in force from its tick on (`Host.ticks`: (host time s, pose), in the order of their times, the last HISTORY s):
what the pose the plate had at any time is read from (host/session/host.py `pose_at`, host/session/modes.py Balance).

In the simulator the host runs the ticks and appends its own. On the served machine the daemon runs them, and the host hears of them later and twice: of
every tick on the tape, in batches, and of one tick in 16 in the telemetry, on a stream of its own (host/served/rtrun.py). `hear` puts what came into one
history, whichever stream brought it and in whatever order. So where the tape has a hole (it stalled, or was dropped) the telemetry's ticks are still there,
20 ms apart, and what comes late goes to its place.

`at` says with each setpoint how far away in time the nearest tick is that tells it. Where none tells it, it is worked out, never an old one as it was: by the
daemon's own filter from the tick before and what it was asked for since (`Host.asked`), in a hole so that it meets the tick at its other end."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Sequence

import numpy as np

from control.estimator import HISTORY

Tick = tuple[float, np.ndarray]

STREAM_OMEGA = 135.0  # rad/s: the filter the daemon follows what it is asked for with, critically damped (rtcore/crates/sp2-core/src/engine/pose_filter.rs)


def forget(ticks: deque[Tick], now: float) -> None:
    """Forgets what is older than HISTORY before `now`, but for the one then in force."""
    while len(ticks) > 1 and ticks[1][0] < now - HISTORY:
        ticks.popleft()


def hear(ticks: deque[Tick], heard: Iterable[tuple[float, Sequence[float] | np.ndarray]], period: float) -> None:
    """Puts each tick of `heard` at its time's place in `ticks`. One closer than half a `period` (s between two ticks) to one that is there is that one, heard
    of again: two ticks are never closer, so a speed read from two of them is one the plate had."""
    for t, pose in heard:
        i = len(ticks)
        while i and ticks[i - 1][0] > t:
            i -= 1
        if (i and t - ticks[i - 1][0] < period / 2) or (i < len(ticks) and ticks[i][0] - t < period / 2):
            continue
        ticks.insert(i, (t, np.asarray(pose, dtype=float)))
    if ticks:
        forget(ticks, ticks[-1][0])


def ask(asked: deque[Tick], t: float, pose: Sequence[float] | np.ndarray) -> None:
    """Keeps a `pose` the daemon was sent at t in `asked`, which goes back two HISTORY: a frame is one old at most, and by then the filter is done with what
    was asked for one before it."""
    asked.append((t, np.asarray(pose, dtype=float)))
    forget(asked, t - HISTORY)


def at(ticks: deque[Tick], asked: deque[Tick], t: float, period: float) -> tuple[np.ndarray, float] | None:
    """(the setpoint in force at t, s from t to the nearest tick known; 0: a tick tells it). Past the last tick: where the daemon's filter has gone from that
    one towards what was `asked`. In a hole (more than two periods): so too from the tick before it, and what that is off by at the tick after it is made up
    evenly on the way (nothing asked: the line between the two). None: before the first tick, or there is none."""
    after: Tick | None = None
    for ti, pose in reversed(ticks):
        if ti <= t:
            if after is None:
                return (pose, 0.0) if t - ti <= 2 * period else (_followed(asked, (ti, pose), t), ti - t)
            if (gap := after[0] - ti) <= 2 * period:
                return pose, 0.0
            off = after[1] - _followed(asked, (ti, pose), after[0])
            return _followed(asked, (ti, pose), t) + off * ((t - ti) / gap), min(ti - t, after[0] - t, key=abs)
        after = (ti, pose)
    return None


def _followed(asked: deque[Tick], last: Tick, t: float) -> np.ndarray:
    """Where the daemon's filter has the setpoint at t: on what was `asked`, but for what is left at t of its distance from that at the `last` tick."""
    if not asked:
        return last[1]
    since, poses = np.array([ti for ti, _ in asked]), np.array([pose for _, pose in asked])

    def on(t: float) -> np.ndarray:
        gone = _gone(t - since)  # (the first of them was in force before)
        return poses[0] + gone[1:] @ np.diff(poses, axis=0)

    return on(t) + (last[1] - on(last[0])) * (1 - _gone(t - last[0]))


def _gone(s: float | np.ndarray) -> np.ndarray:
    """The share of a step the filter has gone, s after it was asked for."""
    w = STREAM_OMEGA * np.maximum(s, 0.0)
    return 1 - (1 + w) * np.exp(-w)
