"""X47b: the real link's USB round trip, from the G474's own STATUS.ack. No new frame, no firmware change.

Only POWER, CONFIG and ORIGIN carry a seq, and the G474 reports the seq of the last one it processed in every STATUS (host/wire.py). So a
sample is a command of those kinds: its write time on the host (`sent`, before the write), and the first STATUS whose ack equals its seq
(`on_status`). The G474 processed it at some point between the write and that STATUS, so each sample is an upper bound with one STATUS
period of resolution (RES_S, 1.25 ms at 800 Hz). A pending command that the ack moves past without naming it was skipped (lost, or its
ack was overtaken): it is dropped and counted, never guessed. TARGET has no seq and is never measured.
"""

from __future__ import annotations

import math
import threading
from collections import deque

RES_S = 1 / 800  # the STATUS period: the resolution of one sample (the G474 reports at its fixed 800 Hz tick)
KEEP = 512  # samples kept for the rolling percentiles
PENDING_MAX = 64  # commands waiting for their ack: a backlog past this drops the oldest (counted)


def _ahead(a: int, b: int) -> bool:
    """a is a later seq than b (16-bit, wrap-aware): the ack has passed b."""
    return 0 < ((a - b) & 0xFFFF) < 0x8000


def _pct(xs: list[float], p: float) -> float:
    """Nearest-rank percentile of a non-empty sorted list."""
    return xs[max(0, math.ceil(p / 100 * len(xs)) - 1)]


def _summary(xs: list[float]) -> dict:
    if not xs:
        return {"n": 0, "p50_ms": None, "p99_ms": None, "max_ms": None, "res_ms": round(RES_S * 1e3, 2)}
    xs = sorted(xs)
    return {"n": len(xs), "p50_ms": round(_pct(xs, 50) * 1e3, 2), "p99_ms": round(_pct(xs, 99) * 1e3, 2),
            "max_ms": round(xs[-1] * 1e3, 2), "res_ms": round(RES_S * 1e3, 2)}


class RttMeter:
    def __init__(self, keep: int = KEEP):
        self._pending: dict[int, float] = {}  # seq -> host link time it was written (insertion order = write order)
        self._samples: deque[float] = deque(maxlen=keep)  # rolling, seconds
        self._window: list[float] = []  # since the last mark(): a run's own
        self.dropped = 0  # pending commands the ack passed over, or that fell out of the backlog
        self._lock = threading.Lock()

    def sent(self, seq: int, t: float) -> None:
        """A seq-bearing command is about to be written at link time t (before the write: a fast ack cannot beat the record)."""
        with self._lock:
            self._pending[seq & 0xFFFF] = t
            while len(self._pending) > PENDING_MAX:
                self._pending.pop(next(iter(self._pending)))
                self.dropped += 1

    def discard(self, seq: int) -> None:
        """The write failed: the command never left, so no ack can come for it."""
        with self._lock:
            self._pending.pop(seq & 0xFFFF, None)

    def on_status(self, ack: int, now: float) -> bool:
        """A STATUS at link time `now` with `ack`. True if it completed a sample. Pending commands the ack has passed without
        naming are dropped (counted); the command it names gets its round trip; the ones it has not reached yet stay pending."""
        sampled = False
        with self._lock:
            t = self._pending.pop(ack & 0xFFFF, None)
            if t is not None and now >= t:
                self._samples.append(now - t)
                self._window.append(now - t)
                sampled = True
            for s in [s for s in self._pending if _ahead(ack, s)]:
                del self._pending[s]
                self.dropped += 1
        return sampled

    def mark(self) -> dict:
        """Start a new per-run window; returns the summary of the one that ended."""
        with self._lock:
            done = _summary(self._window)
            self._window = []
        return done

    def summary(self) -> dict:
        """The rolling window's round trips: n, p50, p99, max (ms), and the resolution they carry (ms)."""
        with self._lock:
            return _summary(list(self._samples))

    def fields(self) -> dict:
        """The link's counters (host/linkcore.py stats): the rolling window, under the rtt_* names."""
        s = self.summary()
        return {"rtt_n": s["n"], "rtt_p50_ms": s["p50_ms"], "rtt_p99_ms": s["p99_ms"], "rtt_max_ms": s["max_ms"],
                "rtt_res_ms": round(RES_S * 1e3, 2), "rtt_dropped": self.dropped}
