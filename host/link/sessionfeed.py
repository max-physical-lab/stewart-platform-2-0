"""The served machine's read feed: readhist.py's poller over the session that is current at each poll and ask."""

from __future__ import annotations

import math
from collections.abc import Callable
from typing import Any

import numpy as np

from host.base.machines import N
from host.link.readhist import ReadFeed, ReadHistory


def running_zero(s) -> np.ndarray:
    """Radians added to the raw reads: the zero the host runs."""
    cal = s.host.cal
    return np.zeros(len(s.calib.zero_error)) if cal is None else np.asarray(cal, float)


class MachineReadFeed(ReadFeed):
    """A read history whose samples and clock mapping belong to one session."""

    def __init__(self, session: Callable[[], Any]):
        self.session = session
        self.source = None
        super().__init__(lambda: None, lambda: np.zeros(N), N)

    def feed_once(self) -> None:
        source = self.session()
        st = source.machine.status()
        zero = running_zero(source)
        with self.lock:
            if source is not self.session():
                return
            if source is not self.source:
                self.hist = ReadHistory(N)
                self.source = source
            self.hist.feed(st, zero)

    def at_with_source(self, ts):
        source = self.session()
        mapped = source.clock.at_monotonic(np.asarray(ts, float)) + source.host.sync.theta
        with self.lock:
            if source is not self.source or source is not self.session():
                q = np.full((np.asarray(ts).size, N), np.nan)
                return q, q.copy(), source
            q, v = self.hist.at(mapped)
            return q, v, source

    def at(self, ts):
        q, v, _ = self.at_with_source(ts)
        return q, v

    def source_current(self, source) -> bool:
        return source is self.session()

    def why(self, ts: float) -> str:
        source = self.session()
        if not math.isfinite(source.host.sync.theta):
            # no fit to map the instant with: named here, not a per-leg distance from a NaN instant (#1667)
            why = "no link time base"
        else:
            t = float(source.clock.at_monotonic(np.asarray([ts], float))[0] + source.host.sync.theta)
            with self.lock:
                why = self.hist.why(t) if source is self.source else "no reads for the current session"
        why += f"; the feed: {self.error}" if self.error else ""
        note = source.host.sync.note()
        return why + (f"; {note}" if note else "")


def machine_feed(session: Callable[[], Any]) -> ReadFeed:
    """The served machine's reads (`session()`, read at each poll and ask: a reopened machine is a new session; host/served/realsession.py: its
    machine's status, the zero error its host drives to), asked at camera instants: the session's link time at the instant (its Clock) plus the
    G474's offset from it (its Host's ClockModel θ, read at each ask: it drifts)."""

    return MachineReadFeed(session)
