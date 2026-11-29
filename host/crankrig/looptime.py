"""The crank-level loop's period statistics: one iteration per 1/hz; an overrun is a period beyond OVERRUN / hz.

Pure (no clock, no I/O): the LegsLoop feeds `observe(period_s)` once per iteration. `summary()` is the whole life of the loop; `mark()`
starts a window (a run's own numbers, from its arming) and `window()` reads it. Both report the same keys:
{"loop_ms_max", "loop_ms_mean", "overruns", "loops"} (ms; 0.0 with no iteration yet)."""

from __future__ import annotations

OVERRUN = 1.5  # x the nominal period: a period above it is an overrun


class _Acc:
    def __init__(self, hz: float):
        self.hz, self.n, self.total, self.peak, self.over = hz, 0, 0.0, 0.0, 0

    def add(self, period: float) -> None:
        self.n += 1
        self.total += period
        self.peak = max(self.peak, period)
        if period > OVERRUN / self.hz:
            self.over += 1

    def out(self) -> dict:
        return {"loop_ms_max": 1e3 * self.peak, "loop_ms_mean": 1e3 * self.total / self.n if self.n else 0.0,
                "overruns": self.over, "loops": self.n}


class LoopStats:
    def __init__(self, hz: float):
        self.hz = hz
        self._life, self._win = _Acc(hz), _Acc(hz)

    def observe(self, period: float) -> None:
        """One iteration's period (s), measured from the previous iteration's start."""
        self._life.add(period)
        self._win.add(period)

    def summary(self) -> dict:
        return self._life.out()

    def mark(self) -> None:
        """Start a new window (a run's arming)."""
        self._win = _Acc(self.hz)

    def window(self) -> dict:
        return self._win.out()
