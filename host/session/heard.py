"""The setpoints the platform was given, each in force from its tick on (`Host.ticks`: (host time s, pose), in the order of their times, the last HISTORY s):
what the pose the plate had at any time is read from (host/session/host.py `pose_at`, host/session/modes.py Balance).

In the simulator the host runs the ticks and appends its own. On the served machine the daemon runs them, and the host hears of them later and twice: of
every tick on the tape, in batches, and of one tick in 16 in the telemetry, on a stream of its own (host/served/rtrun.py). `hear` puts what came into one
history, whichever stream brought it and in whatever order. So where the tape has a hole (it stalled, or was dropped) the telemetry's ticks are still there,
20 ms apart, and what comes late goes to its place.

`at` never gives a setpoint for a time it is not known for: no pose is None."""

from __future__ import annotations

from collections import deque
from collections.abc import Iterable, Sequence

import numpy as np

from control.estimator import HISTORY

Tick = tuple[float, np.ndarray]

# s: between two ticks this far apart at most the plate is taken to have gone straight. The telemetry's are 20 ms apart, and in that time the plate of a
# balance bends off the line by 0.1 deg at most (its tilt turns at 30 deg/s and changes that at ~2000 deg/s²: a h² / 8). One of them lost (40 ms) is 0.4 deg
HOLE = 0.03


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


def at(ticks: deque[Tick], t: float, period: float) -> np.ndarray | None:
    """The setpoint in force at t. In a hole of the history (HOLE at most) the pose on the line between its two ends. None where it is not known: in a longer
    hole, before the first tick, and more than two periods after the last."""
    after: Tick | None = None
    for ti, pose in reversed(ticks):
        if ti <= t:
            if after is None:
                return pose if t - ti <= 2 * period else None
            if (gap := after[0] - ti) <= 2 * period:
                return pose
            return pose + (after[1] - pose) * ((t - ti) / gap) if gap <= HOLE else None
        after = (ti, pose)
    return None
