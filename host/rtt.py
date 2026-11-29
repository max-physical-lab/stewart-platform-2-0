"""X47b: the real link's USB round trip. No new frame, no firmware change. Two sources, each an upper bound with one STATUS period
(RES_S, 1.25 ms at 800 Hz) of resolution:

- AckRtt (rtt_ack_*): a POWER, CONFIG or ORIGIN carries a seq, and STATUS.ack is the seq of the last one the G474 processed. Timed from its
  write to the first STATUS that names it. A pending one the ack moves past without naming it was skipped: dropped, never guessed.
- TargetRtt (rtt_*): STATUS.tgt is how many TARGET frames the G474 has applied, mod 65536 (host/wire.py). TARGET is written every tick during
  a move, so every applied TARGET gives a sample. The n-th applied since alignment pairs with the n-th written; its sample is the first
  STATUS that shows its count, minus its write time. Alignment: the first STATUS of a connection; every TARGET written before it counts as
  applied (the handshake sends none before the first STATUS). A count that runs past the writes means the G474 reset: re-align.
  A TARGET the G474 rejects leaves the count behind the writes with no marker of its own, so the count alone cannot see it. The G474's
  bad_crc (health frame, 10 Hz) does: each rejected PC frame is one the count skipped (dropped_by). Only CRC failures are witnessed; a frame
  the G474 refuses for its content is not (documented limit).
"""

from __future__ import annotations

import math
import threading
from collections import deque

RES_S = 1 / 800  # the STATUS period: the resolution of one sample (the G474 reports at its fixed 800 Hz tick)
KEEP = 512  # samples kept for the rolling percentiles
PENDING_MAX = 64  # ack source: commands waiting for their ack; a backlog past this drops the oldest (counted)
TARGET_KEEP = 256  # TARGET source: written TARGETs kept for pairing (0.32 s at 800 Hz, past any latency the link sees)
DROP_MARGIN = 0.100  # s: a drop's samples reach back this far before the witness's window (a write this old is past any one-TARGET slip)


def _ahead(a: int, b: int) -> bool:
    """a is a later seq than b (16-bit, wrap-aware): the ack has passed b."""
    return 0 < ((a - b) & 0xFFFF) < 0x8000


def _pct(xs: list[float], p: float) -> float:
    """Nearest-rank percentile of a non-empty sorted list."""
    return xs[max(0, math.ceil(p / 100 * len(xs)) - 1)]


def _summary(xs: list[float]) -> dict:
    if not xs:
        return {"n": 0, "p50_ms": None, "p99_ms": None, "max_ms": None}
    xs = sorted(xs)
    return {"n": len(xs), "p50_ms": round(_pct(xs, 50) * 1e3, 2), "p99_ms": round(_pct(xs, 99) * 1e3, 2),
            "max_ms": round(xs[-1] * 1e3, 2)}


class AckRtt:
    """The ack source: POWER, CONFIG, ORIGIN write -> the STATUS naming their seq."""

    def __init__(self, keep: int = KEEP):
        self._pending: dict[int, float] = {}  # seq -> host link time it was written (insertion order = write order)
        self._samples: deque[float] = deque(maxlen=keep)  # rolling, seconds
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
                sampled = True
            for s in [s for s in self._pending if _ahead(ack, s)]:
                del self._pending[s]
                self.dropped += 1
        return sampled

    def reset(self) -> None:
        """The link reopened: the pending seqs belong to the old connection."""
        with self._lock:
            self._pending.clear()

    def summary(self) -> dict:
        with self._lock:
            return _summary(list(self._samples))


class TargetRtt:
    """The TARGET-count source: a TARGET written -> the STATUS whose tgt first counts it applied."""

    def __init__(self, keep: int = KEEP):
        self._writes: dict[int, float] = {}  # index (1-based count written since the link opened) -> write time, not yet paired
        self._n_written = 0
        self._base: int | None = None  # pairing: the n-th applied since alignment pairs with index base + n; None: not aligned
        self._n_applied = 0  # applied since alignment, by the STATUS counts
        self._T_last = 0  # STATUS.tgt at the last STATUS
        self._samples: deque[tuple[float, float]] = deque(maxlen=keep)  # (write time, rtt s)
        self._window: list[tuple[float, float]] = []  # since the last mark()
        self.dropped = 0  # TARGETs the G474 rejected (witnessed by bad_crc, see dropped_by)
        self.realigns = 0  # re-bases: a drop witnessed, or a G474 whose count ran past what was written (a reset)
        self.unmatched = 0  # applied counts with no write on record (not timed)
        self._lock = threading.Lock()

    def reset(self) -> None:
        """The link reopened: alignment starts over at the next STATUS."""
        with self._lock:
            self._writes.clear()
            self._base = None

    def sent(self, t: float) -> None:
        """A TARGET was written at link time t (after the write: one that failed never reached the G474)."""
        with self._lock:
            self._n_written += 1
            self._writes[self._n_written] = t
            while len(self._writes) > TARGET_KEEP:
                self._writes.pop(next(iter(self._writes)))

    def on_status(self, tgt: int, now: float) -> int:
        """A STATUS at link time `now` with `tgt`. Returns how many samples it completed."""
        with self._lock:
            if self._base is None:
                self._align(tgt)
                return 0
            adv = (tgt - self._T_last) & 0xFFFF  # TARGETs the G474 applied since the last STATUS (mod 65536)
            if self._base + self._n_applied + adv > self._n_written:  # it counts writes we never made: it reset
                self.realigns += 1
                self._align(tgt)
                return 0
            self._T_last = tgt
            got = 0
            for _ in range(adv):
                self._n_applied += 1
                t = self._writes.pop(self._base + self._n_applied, None)
                if t is None:
                    self.unmatched += 1
                elif now >= t:
                    self._samples.append((t, now - t))
                    self._window.append((t, now - t))
                    got += 1
            return got

    def dropped_by(self, n: int, since: float) -> None:
        """The G474 rejected n PC frames since link time `since` (its bad_crc grew by n, host/linkcore.py): n TARGETs the count skipped.
        The count is behind the writes by n from there on, so the pairing moves past n writes. Every sample since `since` (paired one
        TARGET off or more) is dropped with it. Which writes were lost is not known, so none of them is guessed."""
        with self._lock:
            if self._base is None or n <= 0:
                return
            self.dropped += n
            self.realigns += 1
            self._base += n
            ptr = self._base + self._n_applied
            for i in [i for i in self._writes if i <= ptr]:
                del self._writes[i]
            cut = since - DROP_MARGIN
            self._samples = deque((s for s in self._samples if s[0] < cut), maxlen=self._samples.maxlen)
            self._window = [s for s in self._window if s[0] < cut]

    def _align(self, tgt: int) -> None:
        """The first STATUS of a connection: every TARGET written before it counts as applied (the handshake sends none before it)."""
        self._base, self._n_applied, self._T_last = self._n_written, 0, tgt
        self._writes.clear()

    def mark(self) -> dict:
        """Start a new per-run window; returns the summary of the one that ended."""
        with self._lock:
            done = _summary([r for _, r in self._window])
            self._window = []
        return done

    def summary(self) -> dict:
        with self._lock:
            return _summary([r for _, r in self._samples])


class Rtt:
    """Both sources, with the counters the link publishes (host/linkcore.py stats)."""

    def __init__(self, keep: int = KEEP):
        self.ack = AckRtt(keep)
        self.tgt = TargetRtt(keep)

    def reset(self) -> None:
        self.ack.reset()
        self.tgt.reset()

    def mark(self) -> dict:
        """A new per-run window on the TARGET source (the one every move feeds)."""
        return self.tgt.mark()

    def fields(self) -> dict:
        s, a = self.tgt.summary(), self.ack.summary()
        return {"rtt_n": s["n"], "rtt_p50_ms": s["p50_ms"], "rtt_p99_ms": s["p99_ms"], "rtt_max_ms": s["max_ms"],
                "rtt_res_ms": round(RES_S * 1e3, 2), "rtt_dropped": self.tgt.dropped, "rtt_realigns": self.tgt.realigns,
                "rtt_ack_n": a["n"], "rtt_ack_p50_ms": a["p50_ms"], "rtt_ack_p99_ms": a["p99_ms"], "rtt_ack_max_ms": a["max_ms"],
                "rtt_ack_dropped": self.ack.dropped}
