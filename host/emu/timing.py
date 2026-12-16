"""The emulator's serving-pass timing: the wall gap between passes its loop did not spend waiting on purpose, and the link lag (plant s
the world is behind the clock). Both are reported in every EMU_WORLD line (host/emu/worldwire.py) and are the measured inputs of
EMU_HANG and AHEAD (host/link/linkio.py, host/session/machsel.py): a bound is a multiple of what was seen here, never a guess."""

from __future__ import annotations

import bisect

GAP_EDGES_MS = (
    1,
    2,
    5,
    10,
    20,
    50,
    100,
    200,
    500,
    1000,
)  # gap histogram bin edges; bin i holds gaps in [edge i-1, edge i), the last is open
LAG_EDGES_MS = (0.5, 1, 2, 4, 8, 16, 32, 64, 128, 256, 512)  # lag histogram bin edges, the same convention


class PassTiming:
    """Cumulative over the emulator's life: the worst gap and lag, and both histograms."""

    def __init__(self) -> None:
        self.last: float | None = None  # perf_counter at the start of the previous pass
        self.waited = (
            0.0  # wall s the current pass has waited on purpose (for the clock or a packet), counted by the caller
        )
        self.passes = 0
        self.gap_max = 0.0  # s: the longest wall time a pass ran without waiting on purpose (a stall, or the scheduler not running it)
        self.gap_max_pass = 0  # the pass that ended at gap_max
        self.lag_max = 0.0  # plant s: the most the world was behind the clock at the end of a pass
        self.lag_max_pass = 0  # the pass that ended at lag_max
        self.gap_hist = [0] * (len(GAP_EDGES_MS) + 1)
        self.lag_hist = [0] * (len(LAG_EDGES_MS) + 1)

    def start_pass(self, now: float) -> None:
        """A pass begins at `now` (perf_counter): its gap is the time since the last pass began, less what that pass waited on purpose."""
        if self.last is not None:
            gap = now - self.last - self.waited
            if gap > self.gap_max:
                self.gap_max, self.gap_max_pass = gap, self.passes
            self.gap_hist[bisect.bisect_right(GAP_EDGES_MS, gap * 1e3)] += 1
        self.last, self.waited = now, 0.0
        self.passes += 1

    def lag(self, behind: float) -> None:
        """The world's lag behind the clock at the end of a pass, plant s (negative: ahead, counted as 0)."""
        ms = max(behind, 0.0) * 1e3
        if ms / 1e3 > self.lag_max:
            self.lag_max, self.lag_max_pass = ms / 1e3, self.passes
        self.lag_hist[bisect.bisect_right(LAG_EDGES_MS, ms)] += 1

    def report(self) -> dict:
        return {
            "passes": self.passes,
            "gap_max_ms": round(self.gap_max * 1e3, 3),
            "gap_max_pass": self.gap_max_pass,
            "gap_hist": self.gap_hist,
            "lag_max_ms": round(self.lag_max * 1e3, 3),
            "lag_max_pass": self.lag_max_pass,
            "lag_hist": self.lag_hist,
        }
