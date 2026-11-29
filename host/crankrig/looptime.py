"""The crank-level loop's period statistics: one iteration per 1/hz; an overrun is a period beyond OVERRUN / hz.

Pure (no clock, no I/O): the LegsLoop feeds `observe(period_s)` once per iteration. `summary()` is the whole life of the loop; `mark()`
starts a window (a run's own numbers, from its arming) and `window()` reads it. Both report the same keys:
{"loop_ms_max", "loop_ms_mean", "overruns", "loops"} (ms; 0.0 with no iteration yet), and
{"p99_ms", "p99_samples"}: the nearest-rank 99th percentile of the periods (ms, the upper edge of its bin; None with no iteration) and the
count it is over.

The percentile is a fixed histogram (BIN_MS bins from 0 to TOP_MS, one overflow bin reported as TOP_MS): observe() is O(1), and the read walks
the bins only when asked. No sample list is kept or sorted: summary() and window() run on the tick thread (refresh_status, 5 Hz)."""

from __future__ import annotations

OVERRUN = 1.5  # x the nominal period: a period above it is an overrun
BIN_MS = 0.01  # the percentile's resolution (ms)
TOP_MS = 100.0  # bins cover [0, TOP_MS); a period at or beyond it lands in the overflow bin, reported as TOP_MS
BINS = round(TOP_MS / BIN_MS)  # 10000 bins; index BINS is the overflow bin


class _Acc:
    def __init__(self, hz: float):
        self.hz, self.n, self.total, self.peak, self.over = hz, 0, 0.0, 0.0, 0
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

    def out(self, hist: bool = False) -> dict:
        d = {"loop_ms_max": 1e3 * self.peak, "loop_ms_mean": 1e3 * self.total / self.n if self.n else 0.0,
             "overruns": self.over, "loops": self.n, "p99_ms": self.p99(), "p99_samples": self.n}
        if hist:  # the whole period histogram, fixed bins (X63 ②): only the non-empty bins, [bin, count]; bin k covers [k, k+1) * BIN_MS
            d["period_hist"] = {"bin_ms": BIN_MS, "top_ms": TOP_MS, "counts": [[k, c] for k, c in enumerate(self.hist) if c]}
        return d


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

    def window(self, hist: bool = False) -> dict:
        """The window's numbers; hist=True adds the period histogram (written into a run's end line, not into the 5 Hz status)."""
        return self._win.out(hist)
