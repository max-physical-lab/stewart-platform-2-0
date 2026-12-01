"""The real link's USB round trip, from frames that carry an ack. No firmware change.

A POWER, CONFIG or ORIGIN carries a seq, and STATUS.ack is the seq of the last one the G474 processed (host/link/wire.py). So a sample is
unambiguous by construction: its write time on the host (recorded before the write), and the first STATUS that names its seq. The G474
processed it at some moment in between, so each sample is an upper bound with one STATUS period (RES_S, 1.25 ms at 800 Hz) of resolution.
A pending command the ack moves past without naming it was skipped: dropped and counted, never guessed.

During a TARGET-only run (drives on) there is no acked frame the host's own safety rules allow: a CONFIG is refused under power by the
safety test (tests/test_link_safety.py: "CONFIG never reaches a powered G474"), and POWER clear/enable/release are refused by the host's
power rules (host/safety/powerrules.py). A probe would bypass a rule, so there is none: no samples in a TARGET-only run until a firmware ping
frame exists.

Not used: a count-based TARGET source. STATUS.tgt cannot tell a lost TARGET from one in flight while the
in-flight depth is 0 to 1, and the depth floor drifts with the clocks, so a loss cannot be inferred from it. Replay of 8.32 h over 124
sessions: 19,206 'losses' (~2,300 per streaming hour), 18,474 of them unrelated to stalls or batches, and no undo ever right; a replay
with late writes runs away (87.8 M corrections), and nothing depends on it. The G474 applies TARGETs about 6 writes behind the host (D/RES):
without a witness a count-based source had 1,500 of 1,999 samples one period off (first version's measurement), and bad_crc frames leave holes in it.
"""

from __future__ import annotations

import math
import threading
from collections import deque

from host.base.rate import FIRMWARE_HZ

RES_S = 1 / FIRMWARE_HZ  # the STATUS period: the resolution of one sample (the G474 reports at its fixed 800 Hz tick)
KEEP = 512  # samples kept for the rolling percentiles
PENDING_MAX = 64  # commands waiting for their ack; a backlog past this drops the oldest (counted)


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


class Rtt:
    """The round trip the link publishes (host/link/linkcore.py stats): the ack source, as rtt_* and the corroboration counters."""

    def __init__(self, keep: int = KEEP):
        self.ack = AckRtt(keep)
        self.crc_frames = 0  # the G474's bad_crc growth: corroboration, logged, never a sample or a shift
        self.crc_while_waiting = 0  # of those, while a POWER/CONFIG/ORIGIN awaited its ack

    def reset(self) -> None:
        self.ack.reset()

    def crc_seen(self, n: int) -> None:
        """The G474 rejected n more of our frames (bad_crc grew by n). Logged for corroboration only."""
        self.crc_frames += n
        if self.ack.waiting():
            self.crc_while_waiting += n

    def fields(self) -> dict:
        a = self.ack.summary()
        return {"rtt_n": a["n"], "rtt_p50_ms": a["p50_ms"], "rtt_p99_ms": a["p99_ms"], "rtt_max_ms": a["max_ms"],
                "rtt_res_ms": round(RES_S * 1e3, 2), "rtt_dropped": self.ack.dropped, "rtt_crc_frames": self.crc_frames}
