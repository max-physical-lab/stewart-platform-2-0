"""The host tick's timing statistics (one timing model, folded in from the former looptime module): the period between ticks as a histogram with its p99, over the
runner's life and over a window. `RealRunner` feeds it each tick (`period.observe`); the crank rig's run takes its own window (`period.mark`, `period.window`)."""

from __future__ import annotations

import threading

# x the nominal period: a period above it is an overrun. Measured on the real loop (105 runs, W-A and W-C): effective period median 6.25 ms
# (not 1/HZ = 5), MAD 1.05 ms (sigma ~1.55), p99.9 11.4 ms. 1.5 x 5 = 7.5 ms sits 0.8 sigma above the median: the loop's own count is
# 308 of 25,215 ticks (1.2 %) over it, while 4.2 % of per-tick periods exceed it (unresolved: the count keeps no per-loop distribution).
# Derived bound median + 3.09 x 1.4826 x MAD = 11.0 ms (alpha 1e-3); not applied.
OVERRUN = 1.5
BIN_MS = 0.01  # the percentile's resolution (ms)
TOP_MS = 100.0  # bins cover [0, TOP_MS); a period at or beyond it lands in the overflow bin, reported as TOP_MS
BINS = round(TOP_MS / BIN_MS)  # 10000 bins; index BINS is the overflow bin


class _Acc:
    def __init__(self, hz: float):
        self.hz = hz
        self.n = 0
        self.total = 0.0
        self.peak = 0.0
        self.over = 0
        self.hist = [0] * (BINS + 1)

    def add(self, period: float) -> None:
        self.n += 1
        self.total += period
        self.peak = max(self.peak, period)
        if period > OVERRUN / self.hz:
            self.over += 1
        self.hist[min(int(period * 1e3 / BIN_MS), BINS)] += 1

    def p99(self) -> float | None:
        """Nearest rank: the smallest bin edge with at least ceil(0.99 n) periods at or below it (integer arithmetic: no float rounding)."""
        if self.n == 0:
            return None
        rank = (99 * self.n + 99) // 100  # ceil(0.99 n)
        cum = 0
        for k, c in enumerate(self.hist):
            cum += c
            if cum >= rank:
                return TOP_MS if k == BINS else round((k + 1) * BIN_MS, 6)
        raise AssertionError("histogram count disagrees with n")

    def out(self) -> dict:
        return {
            "loop_ms_max": 1e3 * self.peak,
            "loop_ms_mean": 1e3 * self.total / self.n if self.n else 0.0,
            "overruns": self.over,
            "loops": self.n,
            "p99_ms": self.p99(),
            "p99_samples": self.n,
        }


class LoopStats:
    def __init__(self, hz: float):
        self.hz = hz
        self._lock = threading.Lock()  # leaf lock: keeps _Acc.n and _Acc.hist consistent across tick and readers (N6)
        self._life, self._win = _Acc(hz), _Acc(hz)

    def observe(self, period: float) -> None:
        """One iteration's period (s), measured from the previous iteration's start, on the link clock. A link hold is not in any period:
        link time does not run while the link is held (Clock.now is frozen), so a held span adds nothing here (checked in `_loop`, which
        passes now() differences only; not tested on its own)."""
        with self._lock:
            self._life.add(period)
            self._win.add(period)

    def summary(self) -> dict:
        with self._lock:
            return self._life.out()

    def mark(self) -> None:
        """Start a new window (a run's arming)."""
        fresh = _Acc(self.hz)
        with self._lock:
            self._win = fresh

    def window(self) -> dict:
        with self._lock:
            return self._win.out()
