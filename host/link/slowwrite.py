"""The link's slow writes, counted per window and not logged one by one (#495).

A write the tick (or an operator's command) makes that takes longer than `count_s` is counted into the window its link time falls
in: how many, the longest and the sum (ms, rounded as the per-write line rounded them, summed in exact hundredths), and how many of
each message. A window is `window_s` of link time; it is written as one `slow_writes` event when it closes: at the first slow write
after its end, from `due` (the reader's pump, so a quiet link still gets its line), or at `flush` (the close). A write over `line_s`
is also its own `slow_write` line, at once: a rare long stall is the one the reader of the log places in time.

The writer pays a counter update per slow write, not a line (a line was ~8 us under the log's lock and 62 % of a stalling link's
bytes, #495). The log's `EventLog` stays synchronous: one line a second is not what the tick needs a queue for, and a queue would
reorder the events the session tee and the ring see.

Thread-safe: writers (the tick, the operator's threads) and the reader share one leaf lock, never held while the log is written.
"""

from __future__ import annotations

import threading
from collections import Counter
from typing import Protocol


class _Log(Protocol):
    def add(self, kind: str, **fields: object) -> dict: ...


class _Clock(Protocol):
    def now(self) -> float: ...


class SlowWrites:
    def __init__(self, log: _Log, clock: _Clock, count_s: float, line_s: float, window_s: float = 1.0):
        self.log, self.clock = log, clock
        self.count_s, self.line_s, self.window_s = count_s, line_s, window_s
        self._lock = threading.Lock()  # leaf lock: guards the open window
        self.opened: float | None = (
            None  # link s the open window began (its first slow write); None when no window is open
        )
        self._n = 0
        self._max_ms = 0.0
        self._sum_c = 0
        self._by_msg = Counter()  # the window: count, longest ms, sum in hundredths of a ms

    def note(self, slow: float, msg: str, now: float) -> None:
        """A write took `slow` s at link time `now` (its start), for a message named `msg`. Never raises into the write path."""
        if slow <= self.count_s:
            return
        ms = round(slow * 1e3, 2)
        closed = None
        with self._lock:
            if self.opened is not None and now - self.opened >= self.window_s:
                closed = self._take()
            if self.opened is None:
                self.opened = now
            self._n += 1
            self._max_ms = max(self._max_ms, ms)
            self._sum_c += round(ms * 100)
            self._by_msg[msg] += 1
        if closed is not None:
            self._write(closed)
        if slow > self.line_s:
            self.log.add("slow_write", ms=ms, msg=msg)

    def due(self) -> None:
        """Close the open window if it is over. The reader calls this per pump: a read without a slow write is what closes it (the
        unlocked look at `opened` is a stale read at worst, one pump late)."""
        if self.opened is None:
            return
        now = self.clock.now()
        with self._lock:
            closed = self._take() if self.opened is not None and now - self.opened >= self.window_s else None
        if closed is not None:
            self._write(closed)

    def flush(self) -> None:
        """Write the open window now, whatever its age (the link closes: nothing counted is lost)."""
        with self._lock:
            closed = self._take() if self.opened is not None else None
        if closed is not None:
            self._write(closed)

    def _take(self) -> dict:
        """The open window's fields, and the window reset (caller holds the lock)."""
        out = {
            "since": self.opened,
            "n": self._n,
            "max_ms": self._max_ms,
            "sum_ms": self._sum_c / 100,
            "by_msg": dict(self._by_msg),
        }
        self.opened = None
        self._n = 0
        self._max_ms = 0.0
        self._sum_c = 0
        self._by_msg = Counter()  # the window: count, longest ms, sum in hundredths of a ms
        return out

    def _write(self, win: dict) -> None:
        self.log.add(
            "slow_writes",
            since=round(win["since"], 6),
            n=win["n"],
            max_ms=win["max_ms"],
            sum_ms=win["sum_ms"],
            by_msg=win["by_msg"],
        )
