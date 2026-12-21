"""The G474's encoder reads as a history, per drive, on the G474's clock: what a streamed camera row pairs with (host/camera/visionstream.py).

A Status carries each drive's LAST read (`t`: when its encoder was read, on the G474's clock as it stamped it; `q`: the angle then).
Fed from every status the caller takes, a new read (its stamp past the last one kept) is appended, so the history holds every read
the caller saw, each at its own stamp, not at the time the caller looked. `at(ts)` interpolates each drive linearly between its two
stamped reads around ts: NaN where ts is outside the kept reads, or where the two reads are further apart than GAP_MAX (no
motion can be trusted across such a gap).

The status must be polled faster than the reads come (a drive is read every ~15 ms: a poll at 50 ms keeps one read in three, and the
interpolation then spans the gaps). ReadFeed is that poller: its own thread, the history behind one lock.

The camera's instants are another clock's: camd stamps a frame's arrival with time.monotonic() (vision/camd.py). ReadFeed.at takes those
and maps them to the G474's clock (`machine_t`: the session's link time at that instant, host/base/clock.py Clock, plus the G474's offset from
it, host/clock/model.py θ), so the reads keep the stamps the G474 gave them and every caller speaks camera time. Until 11-30 the history was
asked at camd's instants as they were: the hub's link time starts at 0 and the G474's at its boot, neither at the machine's uptime, so no
row ever found a read (every still "the plate moved", every streamed row "no trusted encoder reads").
"""

from __future__ import annotations

import bisect
import math
import threading
import time
from collections import deque
from collections.abc import Callable
from itertools import islice
from typing import Any

import numpy as np

GAP_MAX = (
    0.05  # s: the two reads around an instant may be this far apart at most (the drives are read at ~67 Hz each, 15 ms)
)
KEEP = 4000  # reads kept per drive: 60 s at 67 Hz
PERIOD = 0.004  # s: ReadFeed polls the status this often (a read is ~15 ms apart per drive: no read is missed)
BACK = 1.0  # s: a stamp this far behind a drive's newest kept is the G474's clock started again (a reset under a running hub), not an old read


class ReadHistory:
    def __init__(self, legs: int = 6, keep: int = KEEP):
        self.legs = legs
        self.t = [deque(maxlen=keep) for _ in range(legs)]  # the G474's s, oldest first
        self.q = [deque(maxlen=keep) for _ in range(legs)]  # rad (the caller's zero applied)
        self.last = [-math.inf] * legs

    def feed(self, st, zero=None) -> int:
        """The reads in a Status not seen before (its per-drive stamps newer than the last kept); -> how many. A stamp more than BACK behind the
        newest kept is a G474 that restarted, its clock from 0: that drive's reads of the clock before are dropped and it is kept (until 12-11 it
        was dropped as an old read, and every one after it until the G474's uptime passed the last: 73 min with no camera row finding a read)."""
        zero = np.zeros(self.legs) if zero is None else np.asarray(zero, float)
        n = 0
        for i in range(self.legs):
            ti = float(st.t[i])
            if math.isfinite(ti) and ti < self.last[i] - BACK:
                self.t[i].clear()
                self.q[i].clear()
                self.last[i] = -math.inf
            if math.isfinite(ti) and ti > self.last[i]:
                self.last[i] = ti
                self.t[i].append(ti)
                self.q[i].append(float(st.q[i]) + float(zero[i]))
                n += 1
        return n

    def at(self, ts) -> tuple[np.ndarray, np.ndarray]:
        """(q, v) at each instant of ts (s, the reads' clock): q (N, legs) rad, v (N, legs) rad/s from the bracketing pair; NaN where no trusted pair."""
        ts = np.asarray(ts, float).reshape(-1)
        q = np.full((len(ts), self.legs), np.nan)
        v = np.full((len(ts), self.legs), np.nan)
        for i in range(self.legs):
            if len(self.t[i]) < 2:
                continue
            tt, qq = self.around(i, ts)
            j = np.searchsorted(tt, ts, side="right")  # tt[j-1] <= ts < tt[j]
            k = np.clip(j, 1, len(tt) - 1)
            t0 = tt[k - 1]
            t1 = tt[k]
            q0 = qq[k - 1]
            q1 = qq[k]
            span = t1 - t0
            good = (j > 0) & (j < len(tt)) & (span > 0) & (span <= GAP_MAX)
            with np.errstate(invalid="ignore", divide="ignore"):
                w = (ts - t0) / span
                q[:, i] = np.where(good, q0 + w * (q1 - q0), np.nan)
                v[:, i] = np.where(good, (q1 - q0) / span, np.nan)
        return q, v

    def around(self, i: int, ts: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
        """Drive i's reads that can bracket an instant of ts, one more on each side, as arrays (the same pairs as the whole history's).
        Only those are converted: the whole 4000 reads per drive held the interpreter 1.1 ms at each camera row (10 Hz), and the host's
        tick ran late (REAL, 2026-12-12: overruns 0.2 % at a hub's start, 1.2 % a minute later)."""
        t, q, n = self.t[i], self.q[i], len(self.t[i])
        lo, hi = 0, n
        if ts.size and np.isfinite(ts).all():
            lo = max(min(bisect.bisect_right(t, float(ts.min())) - 1, n - 2), 0)
            hi = min(max(bisect.bisect_right(t, float(ts.max())) + 1, lo + 2), n)
        return np.fromiter(islice(t, lo, hi), float, hi - lo), np.fromiter(islice(q, lo, hi), float, hi - lo)

    def why(self, t: float) -> str:
        """Why `at(t)` has no trusted pair, in numbers: the instant against each drive's kept reads (span, count) and the pair around it."""
        out = []
        for i in range(self.legs):
            if len(self.t[i]) < 2:
                out.append(f"{i}: {len(self.t[i])} reads")
                continue
            tt = np.asarray(self.t[i])
            j = int(np.searchsorted(tt, t, side="right"))
            if j == 0 or j == len(tt):
                out.append(
                    f"{i}: t {t - tt[-1]:+.3f} s from the newest read ({len(tt)} kept over {tt[-1] - tt[0]:.2f} s)"
                )
            elif tt[j] - tt[j - 1] > GAP_MAX:
                out.append(f"{i}: reads {(tt[j] - tt[j - 1]) * 1e3:.0f} ms apart around t (> {GAP_MAX * 1e3:.0f})")
        return "; ".join(out)


class ReadFeed:
    """The machine's status polled on a thread of its own (PERIOD) into a ReadHistory: `start()` / `stop()`; `at(ts)` under the lock, ts
    camera instants (time.monotonic) mapped by `machine_t` to the G474's clock (identity: the caller's instants are the G474's already).
    `status()` and `zero()` are the machine's and the calibration's (zero error, rad per leg); a poll that raises is kept in `error`, and the
    feed carries on."""

    def __init__(
        self,
        status: Callable[[], object],
        zero: Callable[[], np.ndarray],
        period: float = PERIOD,
        machine_t: Callable[[np.ndarray], np.ndarray] = lambda ts: ts,
        note: Callable[[], str] = lambda: "",
    ):
        self.status = status
        self.zero = zero
        self.period = period
        self.machine_t = machine_t
        self.note = note
        self.hist = ReadHistory()
        self.lock = threading.Lock()
        self.error: str | None = None
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, name="read-feed", daemon=True)

    def start(self) -> None:
        if not self._thread.is_alive():
            self._thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self._thread.is_alive() and threading.current_thread() is not self._thread:
            self._thread.join(1.0)

    def feed_once(self) -> None:
        """One poll now (the caller's last word before it reads the history)."""
        st, z = self.status(), self.zero()
        with self.lock:
            self.hist.feed(st, z)

    def at(self, ts) -> tuple[np.ndarray, np.ndarray]:
        """ReadHistory.at at camera instants ts (s, time.monotonic)."""
        t = self.machine_t(np.asarray(ts, float))
        with self.lock:
            return self.hist.at(t)

    def at_with_source(self, ts):
        q, v = self.at(ts)
        return q, v, None

    def source_current(self, source) -> bool:
        return source is None

    def why(self, ts: float) -> str:
        """ReadHistory.why at a camera instant."""
        t = float(self.machine_t(np.asarray([ts], float))[0])
        with self.lock:
            why = self.hist.why(t) + (f"; the feed: {self.error}" if self.error else "")
        return why + (f"; {n}" if (n := self.note()) else "")

    def _run(self) -> None:
        while not self._stop.is_set():
            try:
                self.feed_once()
                self.error = None
            except Exception as e:  # noqa: BLE001 the machine's link or the status: kept; the feed carries on
                self.error = f"{type(e).__name__}: {e}"
            time.sleep(self.period)


def running_zero(s) -> np.ndarray:
    """Radians added to the raw reads. A trim reaches the host before the file."""
    cal = s.host.cal
    return np.zeros(len(s.calib.zero_error)) if cal is None else np.asarray(cal, float)


class MachineReadFeed(ReadFeed):
    """A read history whose samples and clock mapping belong to one session."""

    def __init__(self, session: Callable[[], Any]):
        self.session = session
        self.source = None
        super().__init__(lambda: None, lambda: np.zeros(6))

    def feed_once(self) -> None:
        source = self.session()
        st = source.machine.status()
        zero = running_zero(source)
        with self.lock:
            if source is not self.session():
                return
            if source is not self.source:
                self.hist = ReadHistory()
                self.source = source
            self.hist.feed(st, zero)

    def at_with_source(self, ts):
        source = self.session()
        mapped = source.clock.at_monotonic(np.asarray(ts, float)) + source.host.sync.theta
        with self.lock:
            if source is not self.source or source is not self.session():
                q = np.full((np.asarray(ts).size, 6), np.nan)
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
