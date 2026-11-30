"""The G474's encoder reads as a history, per drive, on the host's clock: what a streamed camera row pairs with (host/visionstream.py).

A Status carries each drive's LAST read (`t`: when its encoder was read, host clock, host/clocksync.py mapped; `q`: the angle then).
Fed from every status the caller takes, a new read (its stamp past the last one kept) is appended, so the history holds every read
the caller saw, each at its own stamp, not at the time the caller looked. `at(ts)` interpolates each drive linearly between its two
stamped reads around ts: NaN where ts is outside the kept reads, or where the two reads are further apart than GAP_MAX (no
motion can be trusted across such a gap). Not thread-safe: one owner (the vision stream's thread) feeds and reads it.
"""

from __future__ import annotations

import math
from collections import deque

import numpy as np

GAP_MAX = 0.05  # s: the two reads around an instant may be this far apart at most (the drives are read at ~67 Hz each, 15 ms)
KEEP = 4000  # reads kept per drive: 60 s at 67 Hz


class ReadHistory:
    def __init__(self, legs: int = 6, keep: int = KEEP):
        self.legs = legs
        self.t = [deque(maxlen=keep) for _ in range(legs)]  # host s, oldest first
        self.q = [deque(maxlen=keep) for _ in range(legs)]  # rad (the caller's zero applied)
        self.last = [-math.inf] * legs

    def feed(self, st, zero=None) -> int:
        """The reads in a Status not seen before (its per-drive stamps newer than the last kept); -> how many."""
        zero = np.zeros(self.legs) if zero is None else np.asarray(zero, float)
        n = 0
        for i in range(self.legs):
            ti = float(st.t[i])
            if math.isfinite(ti) and ti > self.last[i]:
                self.last[i] = ti
                self.t[i].append(ti)
                self.q[i].append(float(st.q[i]) + float(zero[i]))
                n += 1
        return n

    def at(self, ts) -> tuple[np.ndarray, np.ndarray]:
        """(q, v) at each instant of ts (s, host clock): q (N, legs) rad, v (N, legs) rad/s from the bracketing pair; NaN where no trusted pair."""
        ts = np.asarray(ts, float).reshape(-1)
        q = np.full((len(ts), self.legs), np.nan)
        v = np.full((len(ts), self.legs), np.nan)
        for i in range(self.legs):
            if len(self.t[i]) < 2:
                continue
            tt, qq = np.asarray(self.t[i]), np.asarray(self.q[i])
            j = np.searchsorted(tt, ts, side="right")  # tt[j-1] <= ts < tt[j]
            k = np.clip(j, 1, len(tt) - 1)
            t0, t1, q0, q1 = tt[k - 1], tt[k], qq[k - 1], qq[k]
            span = t1 - t0
            good = (j > 0) & (j < len(tt)) & (span > 0) & (span <= GAP_MAX)
            with np.errstate(invalid="ignore", divide="ignore"):
                w = (ts - t0) / span
                q[:, i] = np.where(good, q0 + w * (q1 - q0), np.nan)
                v[:, i] = np.where(good, (q1 - q0) / span, np.nan)
        return q, v
