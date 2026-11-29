"""X47b: the real link's USB round trip. No new frame, no firmware change. Two sources, each an upper bound with one STATUS period
(RES_S, 1.25 ms at 800 Hz) of resolution:

- AckRtt (rtt_ack_*): a POWER, CONFIG or ORIGIN carries a seq, and STATUS.ack is the seq of the last one the G474 processed. Timed from its
  write to the first STATUS that names it. A pending one the ack moves past without naming it was skipped: dropped, never guessed.
- TargetRtt (rtt_*): STATUS.tgt is how many TARGET frames the G474 has applied, mod 65536 (host/wire.py). TARGET is written every tick during
  a move, so every applied TARGET gives a sample. The n-th applied since alignment pairs with the n-th written; its sample is the first
  STATUS that shows its count, minus its write time.

  A lost TARGET (a CRC failure, a frame the G474 refuses for its content, anything) leaves the count one behind for good, and the count alone
  cannot show it while frames are in flight. The witness is the in-flight depth: k = (written by the STATUS's receive time) − applied. It
  sits at a floor (about D/RES, the G474's delay in TARGETs) and USB batching only raises it above that floor. So a windowed minimum over
  DEPTH_WIN STATUS is stable; a persistent rise of it is one lost TARGET per unit of rise: the pairing moves past them, the samples since the
  last clean STATUS go, and `dropped` counts them. A fall below the floor cannot be a loss (the G474 cannot apply what it did not get): it is
  a backlog applied in a burst, so the floor follows it, and a rise undone within UNDO_WIN is undone too. A count that runs past the writes
  is a G474 reset: re-align.
  bad_crc (health frame) is corroboration only, logged, never a shift: it also counts a corrupted POWER or CONFIG, and a content-refused
  TARGET does not raise it.
"""

from __future__ import annotations

import bisect
import math
import threading
from collections import deque

RES_S = 1 / 800  # the STATUS period: the resolution of one sample (the G474 reports at its fixed 800 Hz tick)
KEEP = 512  # samples kept for the rolling percentiles
PENDING_MAX = 64  # ack source: commands waiting for their ack; a backlog past this drops the oldest (counted)
TARGET_KEEP = 256  # TARGET source: written TARGETs kept for pairing (0.32 s at 800 Hz, past any latency the link sees)
WRITES_KEEP = 4096  # TARGET source: write times kept for the in-flight depth (5 s at 800 Hz)
ARM_STATUS = 80  # STATUS after an alignment before the depth is trusted: the pipe fills over one delay (100 ms)
DEPTH_WIN = 40  # STATUS (50 ms): the windowed minimum of the depth; a rise shorter than this is jitter, not a loss
UNDO_WIN = 80  # STATUS: a rise the depth falls back from inside this window was a backlog, not a loss
DROP_MARGIN = 0.020  # s: samples reach back this far before a step's clean STATUS (a loss's pairing error starts a G474 delay after its write)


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

    def waiting(self) -> bool:
        """A POWER, CONFIG or ORIGIN is awaiting its ack."""
        with self._lock:
            return bool(self._pending)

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
    """The TARGET-count source: a TARGET written -> the STATUS whose tgt first counts it applied; the in-flight depth finds the losses."""

    def __init__(self, keep: int = KEEP):
        self._writes: dict[int, float] = {}  # index (1-based count written since the link opened) -> write time, not yet paired
        self._wtimes: list[float] = []  # write times in index order, the depth's: entry p is the write _wfirst + p
        self._wfirst = 1
        self._n_written = 0
        self._base: int | None = None  # pairing: the n-th applied since alignment pairs with index base + n; None: not aligned
        self._n_applied = 0  # applied since alignment, by the STATUS counts
        self._T_last = 0  # STATUS.tgt at the last STATUS
        self._status_n = 0  # STATUS since the alignment
        self._depth: deque[int] = deque(maxlen=DEPTH_WIN)  # the in-flight depth, last DEPTH_WIN STATUS
        self._floor: int | None = None  # the depth's floor: None until ARM_STATUS and a full window have passed
        self._clean_t = 0.0  # link time of the last STATUS at the floor (the samples before it are trusted)
        self._undo: tuple[int, int, int] | None = None  # (step, floor before it, STATUS count at it): undone if the depth falls back
        self._samples: deque[tuple[float, float]] = deque(maxlen=keep)  # (write time, rtt s)
        self._window: list[tuple[float, float]] = []  # since the last mark()
        self.dropped = 0  # TARGETs the G474 never applied: each step of the floor
        self.realigns = 0  # steps of the floor, undone steps, and G474 resets (the count ran past the writes)
        self.fell = 0  # falls below the floor (a backlog applied in a burst): the floor follows, nothing is dropped
        self.unmatched = 0  # applied counts with no write on record (not timed)
        self._lock = threading.Lock()

    def reset(self) -> None:
        """The link reopened: alignment starts over at the next STATUS."""
        with self._lock:
            self._writes.clear()
            self._base = None

    def sent(self, t: float) -> None:
        """A TARGET is about to be written at link time t (before the write: a STATUS that counts it can come before the write returns)."""
        with self._lock:
            self._n_written += 1
            self._writes[self._n_written] = t
            self._wtimes.append(t)
            while len(self._writes) > TARGET_KEEP:
                self._writes.pop(next(iter(self._writes)))
            if len(self._wtimes) > WRITES_KEEP:
                del self._wtimes[:WRITES_KEEP // 2]
                self._wfirst += WRITES_KEEP // 2

    def unsent(self) -> None:
        """The last TARGET recorded never left (its write failed): it is taken back out of the count before any STATUS can see it."""
        with self._lock:
            if self._n_written == 0:
                return
            self._writes.pop(self._n_written, None)
            self._n_written -= 1
            if self._wtimes:
                self._wtimes.pop()

    def on_status(self, tgt: int, now: float) -> int:
        """A STATUS at link time `now` with `tgt`. Returns how many samples it completed."""
        with self._lock:
            if self._base is None:
                self._align(tgt, now)
                return 0
            adv = (tgt - self._T_last) & 0xFFFF  # TARGETs the G474 applied since the last STATUS (mod 65536)
            if self._base + self._n_applied + adv > self._n_written:  # it counts writes we never made: it reset
                self.realigns += 1
                self._align(tgt, now)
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
            self._status_n += 1
            depth = self._n_by(now) - (self._base + self._n_applied)
            if self._floor is None or depth <= self._floor:
                self._clean_t = now
            if self._status_n >= ARM_STATUS:
                self._depth.append(depth)
                if len(self._depth) == DEPTH_WIN:
                    m = min(self._depth)
                    if self._floor is None:
                        self._floor = m
                        self._depth.clear()
                    elif m > self._floor:
                        self._step(m - self._floor, now)
                    elif m < self._floor:
                        self._fell(m)
            return got

    def _n_by(self, t: float) -> int:
        """How many TARGETs were written at or before link time t."""
        return self._wfirst - 1 + bisect.bisect_right(self._wtimes, t)

    def _step(self, step: int, now: float) -> None:
        """The depth's floor rose by `step` and stayed up for DEPTH_WIN STATUS: `step` TARGETs were lost. The pairing moves past them, and
        the samples since the last clean STATUS (paired off by those losses) go."""
        floor_before = self._floor
        self._base += step
        self.dropped += step
        self.realigns += 1
        ptr = self._base + self._n_applied
        for i in [i for i in self._writes if i <= ptr]:
            del self._writes[i]
        cut = self._clean_t - DROP_MARGIN
        self._samples = deque((s for s in self._samples if s[0] < cut), maxlen=self._samples.maxlen)
        self._window = [s for s in self._window if s[0] < cut]
        self._undo = (step, floor_before, self._status_n)
        self._depth.clear()

    def _fell(self, m: int) -> None:
        """The depth fell below the floor: a backlog the G474 applied in a burst (a loss cannot lower it). Undo a rise this recent, else the
        floor follows the fall."""
        if self._undo is not None and self._status_n - self._undo[2] <= UNDO_WIN and m <= self._undo[1]:
            step = self._undo[0]
            self._base -= step
            self.dropped -= step
            self.realigns += 1
            self._undo = None
        else:
            self._floor = m
            self.fell += 1
        self._depth.clear()

    def _align(self, tgt: int, now: float) -> None:
        """The first STATUS of a connection: every TARGET written before it counts as applied (the handshake sends none before it)."""
        self._base, self._n_applied, self._T_last = self._n_written, 0, tgt
        self._writes.clear()
        self._status_n, self._floor, self._undo, self._clean_t = 0, None, None, now
        self._depth.clear()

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
        self.crc_frames = 0  # the G474's bad_crc growth, corroboration only
        self.crc_while_waiting = 0  # of those, while a POWER/CONFIG/ORIGIN awaited its ack (their own loss, not a TARGET's)

    def reset(self) -> None:
        self.ack.reset()
        self.tgt.reset()

    def crc_seen(self, n: int) -> None:
        """The G474 rejected n more of our frames (bad_crc grew by n). Logged for corroboration: it never shifts the pairing."""
        self.crc_frames += n
        if self.ack.waiting():
            self.crc_while_waiting += n

    def mark(self) -> dict:
        """A new per-run window on the TARGET source (the one every move feeds)."""
        return self.tgt.mark()

    def fields(self) -> dict:
        s, a = self.tgt.summary(), self.ack.summary()
        return {"rtt_n": s["n"], "rtt_p50_ms": s["p50_ms"], "rtt_p99_ms": s["p99_ms"], "rtt_max_ms": s["max_ms"],
                "rtt_res_ms": round(RES_S * 1e3, 2), "rtt_dropped": self.tgt.dropped, "rtt_realigns": self.tgt.realigns,
                "rtt_fell": self.tgt.fell, "rtt_crc_frames": self.crc_frames,
                "rtt_ack_n": a["n"], "rtt_ack_p50_ms": a["p50_ms"], "rtt_ack_p99_ms": a["p99_ms"], "rtt_ack_max_ms": a["max_ms"],
                "rtt_ack_dropped": self.ack.dropped}
