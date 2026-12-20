"""The link clock's shared records: small float64 records in one mapped file, each written by one process and read by another.

A record is four floats `[version, a, b, c]`; `version` 0 means it was never written. The records are read and written under the file's
`fcntl.flock` exclusive lock: the kernel's lock is the memory ordering a plain store to a shared mmap lacks (on arm64 a store may become
visible out of order, so a seqlock with plain loads and stores can show an even count with mixed values). Linux's seqlock needs
smp_wmb/smp_rmb for that reason; Python has no such barriers, and the lock's acquire and release are the ones it has. flock is per open
file description: each `Records` opens its own descriptor, so two of them in one process exclude each other too.

A process that stops (SIGSTOP) while it holds the lock keeps it, so no waiter waits unbounded:
- a read of a record read before tries the lock once and, if it is held, returns the last value this object read: the host's tick reads
  the clock every period, and a writer the scheduler preempted inside its few-microsecond section must not stall the tick (a stale record
  is the previous consistent one; a record that stays stale is a stall, which the watchdog already judges);
- a record never read before waits `RECORD_FIRST_WAIT` and then raises: a zero is never a value.
- a write waits `RECORD_LOCK_WAIT` and returns False if the lock is still held; the caller decides (a publish is skipped for one pass).
"""

from __future__ import annotations

import fcntl
import os
import threading
import time

RECORD = 4  # float64s per record: the version and three values
RECORD_LOCK_WAIT = (
    0.01  # wall s a write waits for a record's lock. A critical section is a few microseconds; 10 ms absorbs a holder
)
# the scheduler descheduled for a while (about 8 tick periods of 1.25 ms) and stays well under the link's silence bound (LINK_TIMEOUT 50 ms),
# so a waiter never holds up the watch for a link timeout. A longer hold is a stopped holder: the last value stands.
RECORD_FIRST_WAIT = (
    1.0  # wall s a record never read before is waited for, then it raises (a stopped writer that never wrote it)
)
LOCK_POLL = 0.0001  # wall s between tries for the lock (a holder's critical section is microseconds)


class Records:
    """`n` float64s (a multiple of RECORD) at `path` (None: this process's own memory). `owner` is True when this object made the file."""

    def __init__(self, path: str | None, n: int):
        import numpy as np

        self.path, self.owner = path, True
        self._mu = (
            threading.RLock()
        )  # this process's threads; flock excludes the other processes (and the other objects here)
        self._last: dict[int, tuple] = {}  # the last value read of each record
        if path is None:
            self.arr, self._fd = np.zeros(n), None
            self.view = self.arr
            return
        fresh = not os.path.exists(path) or os.path.getsize(path) != 8 * n
        self.arr = np.memmap(path, np.float64, "w+" if fresh else "r+", shape=(n,))
        self.view = self.arr.view(
            np.ndarray
        )  # the same memory as a plain array: a slice of a memmap builds a memmap (its __array_finalize__), 3 of the 5 µs a read took
        self._fd = os.open(path, os.O_RDWR)  # (non-inheritable: a child process never shares this lock)
        self.owner = fresh

    def _lock(self, wait: float) -> bool:
        fd = self._fd
        assert fd is not None  # (callers hold no lock of an in-memory Records)
        deadline = time.monotonic() + wait
        while True:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                return True
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    return False
                time.sleep(LOCK_POLL)

    def read(self, at: int) -> tuple:
        """(version, a, b, c) of the record at `at`, read under the lock. Lock held: the last value this object read; none yet: raises."""
        with self._mu:
            if self._fd is None:
                return tuple(self.view[at : at + RECORD].tolist())
            wait = (
                0.0 if at in self._last else RECORD_FIRST_WAIT
            )  # (one try once a value is known: the module docstring)
            if self._lock(wait):
                try:
                    vals = tuple(self.view[at : at + RECORD].tolist())
                finally:
                    fcntl.flock(self._fd, fcntl.LOCK_UN)
                self._last[at] = vals
                return vals
            if at in self._last:
                return self._last[at]
            raise OSError(
                f"clock record at {at} in {self.path}: locked for {RECORD_FIRST_WAIT:g} s and never read: its writer is stopped "
                "while holding it, or the file is not a clock"
            )

    def read_pair(self) -> tuple[tuple, tuple, bool]:
        """The records at 0 and RECORD (the clock's segment and progress, adjacent in the file): the same values `read(0)` and `read(RECORD)`
        return, under one lock where those two take two. Each keeps `read`'s fallback: a lock held gives the last values this object read;
        a record never read before waits RECORD_FIRST_WAIT and then raises. The third result says whether the pair was read under the lock."""
        with self._mu:
            if self._fd is None:
                vals = tuple(self.view[: 2 * RECORD].tolist())
                return vals[:RECORD], vals[RECORD:], True
            known = 0 in self._last and RECORD in self._last
            if self._lock(0.0 if known else RECORD_FIRST_WAIT):
                try:
                    vals = tuple(self.view[: 2 * RECORD].tolist())
                finally:
                    fcntl.flock(self._fd, fcntl.LOCK_UN)
                self._last[0], self._last[RECORD] = vals[:RECORD], vals[RECORD:]
                return vals[:RECORD], vals[RECORD:], True
            if known:
                return self._last[0], self._last[RECORD], False
            raise OSError(
                f"clock records at 0 and {RECORD} in {self.path}: locked for {RECORD_FIRST_WAIT:g} s and never read: its writer is stopped "
                "while holding it, or the file is not a clock"
            )

    def write_segment_if_pair(self, segment: tuple, progress: tuple, vals: tuple) -> bool:
        """Write a segment only if both records still match the locked snapshot."""
        with self._mu:
            if self._fd is not None and not self._lock(0.0):
                return False
            try:
                if self.view[0] != segment[0] or self.view[RECORD] != progress[0]:
                    return False
                self.view[0] = max(float(self.view[0]) + 1.0, 1.0)
                self.view[1:RECORD] = vals
                self._last[0] = tuple(self.view[:RECORD].tolist())
                return True
            finally:
                if self._fd is not None:
                    fcntl.flock(self._fd, fcntl.LOCK_UN)

    def write(self, at: int, vals: tuple, wait: float = RECORD_LOCK_WAIT) -> bool:
        """The record at `at` set to `vals` (the version counts up), under the lock. False if the lock stayed held past `wait`."""
        with self._mu:
            if self._fd is not None and not self._lock(wait):
                return False
            try:
                v = self.view
                v[at] = max(float(v[at]) + 1.0, 1.0)
                v[at + 1 : at + 1 + len(vals)] = vals
            finally:
                if self._fd is not None:
                    fcntl.flock(self._fd, fcntl.LOCK_UN)
            self._last[at] = tuple(
                self.view[at : at + RECORD].tolist()
            )  # (this object's own writes are its last values too)
            return True

    def detach(self) -> None:
        """Let go of the file: the values from now on are this object's own copy."""
        import numpy as np

        with self._mu:
            if self._fd is not None:
                self.arr = self.view = np.array(self.arr)
                os.close(self._fd)
                self._fd = None
