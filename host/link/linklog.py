"""What the real link records (lessons-from-1.0 E: everything kept, nothing filtered; analysis reads the files).

`EventLog`: what happened on the link, in order: a ring in memory and, with a path, one JSON object a line.
Thread-safe: `add(kind, **fields)` stamps the event with the link clock. With `raw=True` (and a path) it also owns
a `RawLog` beside it (`<path>.raw.<n>`), which `close()` closes.

`RawLog`: every byte that crossed the wire, with its direction and link time: the TARGETs and POWER/CONFIG frames
written (`down`, the exact frame) and what was read (`up`, the chunk as the pipe gave it, garbage included). Records
are  <t f64, dir u8, n u32> + n bytes, appended to segment files of at most `segment` bytes; at most `keep` segments
stay (the oldest is deleted when a new one starts): 32 MB x 16 is ~45 min of a streaming link (about 180 KB/s).
`read_raw(path)` yields (t, dir, bytes) in order; `replay(path)` decodes them with the wire codec (one decoder a
direction) into (t, dir, message).
"""

from __future__ import annotations

import json
import logging
import queue
import struct
import threading
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import TYPE_CHECKING, Iterator

from .. import jsonlog
from . import wire

if TYPE_CHECKING:
    from .linkio import Clock

HEAD = struct.Struct("<dBI")
DOWN, UP = 0, 1
SEGMENT = 32 << 20
KEEP = 16


BATCH = 512  # records the raw writer joins into one write at most
QUEUE = 8192  # records the raw writer may be behind by (~4 s of a streaming link) before it drops, counted


_LOG = logging.getLogger("host.link")


def io_error(owner: str, what: str, e: Exception) -> None:
    """The one error line a log that cannot write says (a log never raises into the safety path: see `Log`). The counts (errors,
    dropped) record the same drop when the stderr is gone too."""
    try:
        jsonlog.event(
            _LOG, logging.ERROR, "log_write_failed", f"host.link: {owner} {what}: {e!r}; its records are counted as dropped from here on", owner=owner
        )
    except OSError:  # the stderr is gone: the counts record the drop
        pass


class RawLog:
    """Records are queued (never blocks the tick: a rotation or a slow disk costs the writer thread, not a TARGET) and written by
    one thread. `add` never raises: a full queue drops the record (`dropped`), a write error (`errors`, the first one on stderr)
    closes the file and every later record is dropped. `close()` writes what is queued first."""

    def __init__(self, path: str | Path, clock: Clock, segment: int = SEGMENT, keep: int = KEEP, queued: int = QUEUE):
        self.base, self.clock, self.segment, self.keep = Path(path), clock, segment, keep
        self.base.parent.mkdir(parents=True, exist_ok=True)
        self.file, self.size, self.n = None, 0, 0
        self._count_lock = threading.Lock()  # leaf lock: guards `dropped` and `errors` across producers and writer
        self.dropped = self.errors = 0
        old = segments(self.base)
        self.n = int(old[-1].suffix[1:]) + 1 if old else 0  # (a restart appends new segments after the old ones)
        self._rotate()
        self.q: queue.Queue = queue.Queue(queued)
        self.thread = threading.Thread(target=self._run, name="raw-log", daemon=True)
        self.thread.start()

    def _rotate(self) -> None:
        if self.file is not None:
            self.file.close()
        self.file, self.size = open(self.base.with_name(f"{self.base.name}.{self.n}"), "wb", buffering=0), 0
        self.n += 1
        for old in segments(self.base)[: -self.keep]:
            old.unlink(missing_ok=True)

    def add(self, direction: int, data: bytes) -> None:
        try:
            self.q.put_nowait(HEAD.pack(self.clock.now(), direction, len(data)) + data)
        except queue.Full:
            with self._count_lock:
                self.dropped += 1

    def dropped_count(self) -> int:
        with self._count_lock:
            return self.dropped

    def _run(self) -> None:
        """One write per drained batch (#325: a syscall per record fell behind 1 kHz STATUS plus 1 kHz ESP lines on a loaded host)."""
        done = False
        while not done:
            batch = [self.q.get()]
            while batch[-1] is not None and len(batch) < BATCH:
                try:
                    batch.append(self.q.get_nowait())
                except queue.Empty:
                    break
            if batch[-1] is None:
                batch.pop()
                done = True
            self._write_all(batch)

    def _write_all(self, recs: list[bytes]) -> None:
        """Whole records, joined up to where the segment rotates."""
        chunk, size = [], self.size
        for r in recs:
            if chunk and size + len(r) > self.segment:
                self._write(b"".join(chunk), len(chunk))
                chunk, size = [], 0  # (the next write starts a segment: _write rotates, r alone being past this one's end)
            chunk.append(r)
            size += len(r)
        if chunk:
            self._write(b"".join(chunk), len(chunk))

    def _write(self, rec: bytes, n: int = 1) -> None:
        """`rec`: `n` whole records."""
        if self.file is None:
            with self._count_lock:
                self.dropped += n
            return
        try:
            if self.size + len(rec) > self.segment and self.size:
                self._rotate()
            self.file.write(rec)  # (unbuffered: a crashed host loses nothing the writer had taken)
            self.size += len(rec)
        except Exception as e:  # noqa: BLE001 a full disk, a volume that went away: the writer thread must outlive it
            with self._count_lock:
                self.errors += 1
                self.dropped += n
            io_error("the raw log", "cannot write", e)
            try:
                self.file.close()
            except OSError:  # the file failed on the write above (its error is said there): a close that fails too changes nothing
                pass
            self.file = None

    def down(self, data: bytes) -> None:
        self.add(DOWN, data)

    def up(self, data: bytes) -> None:
        self.add(UP, data)

    def close(self) -> None:
        if self.thread.is_alive():
            try:
                self.q.put(None, timeout=5.0)  # (waits only while the writer is behind: close is not on the tick)
            except queue.Full:
                pass
            self.thread.join(5.0)
        if self.file is not None:
            try:
                self.file.close()
            except OSError:  # close after a failed write (said where it failed): nothing more to record
                pass
            self.file = None


PIN_SETS = 3  # faults whose raw segments stay (older sets are deleted: each can hold KEEP x SEGMENT bytes the rotation would have dropped)


def pin(raw: RawLog, name: str) -> list[str]:
    """Hard-link every segment now on disk (the one being written too: its link keeps growing until it rotates) to `<base>.pin<name>.<n>`: the
    rotation unlinks only the `.raw.<n>` names, so the data stays, with no copy. Beyond PIN_SETS the oldest sets are deleted. Returns the names."""
    import os

    base = Path(str(raw.base).removesuffix(".raw"))
    out = []
    for seg in segments(raw.base):
        dst = base.with_name(f"{base.name}.pin{name}.{seg.suffix[1:]}")
        try:
            os.link(seg, dst)
            out.append(dst.name)
        except FileExistsError:
            out.append(dst.name)
        except OSError as e:
            io_error("the raw log", f"cannot pin {seg.name}", e)
    sets = sorted({p.name.split(".pin")[1].split(".")[0] for p in base.parent.glob(f"{base.name}.pin*.*")}, key=lambda s: int(s) if s.isdigit() else 0)
    for old in sets[:-PIN_SETS]:
        for p in base.parent.glob(f"{base.name}.pin{old}.*"):
            p.unlink(missing_ok=True)
    return out


def segments(base: str | Path) -> list[Path]:
    """The raw log's segment files, oldest first."""
    base = Path(base)
    found = [p for p in base.parent.glob(f"{base.name}.*") if p.suffix[1:].isdigit()]
    return sorted(found, key=lambda p: int(p.suffix[1:]))


def read_raw(base: str | Path) -> Iterator[tuple[float, int, bytes]]:
    for seg in segments(base):
        data = seg.read_bytes()
        at = 0
        while at + HEAD.size <= len(data):
            t, direction, n = HEAD.unpack_from(data, at)
            at += HEAD.size
            if at + n > len(data):
                break  # (the last record of a crashed host: cut)
            yield t, direction, data[at : at + n]
            at += n


def replay(base: str | Path) -> Iterator[tuple[float, int, object]]:
    decoders = {DOWN: wire.Decoder(), UP: wire.Decoder()}
    for t, direction, data in read_raw(base):
        for msg in decoders[direction].feed(data):
            yield t, direction, msg


class EventLog:
    def __init__(
        self, path: str | Path | None = None, clock: Clock | None = None, keep: int = 5000, raw: bool = False, raw_segment: int = SEGMENT, raw_keep: int = KEEP
    ):
        if clock is None:
            from .linkio import Clock  # linkio re-exports this module's classes: it cannot be imported at the top  # lazy: breaks import cycle

            clock = Clock()
        self.clock, self.ring, self.lock = clock, deque(maxlen=keep), threading.Lock()
        self.file, self.raw, self.errors, self.failed = None, None, 0, False
        self.observer: Callable[[dict], None] | None = (
            None  # one callback(ev) told every event after it is kept (a session recording's tee: host/served/realsessionrec.py); never raises out
        )
        if path is not None:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            self.file = open(path, "a", buffering=1)
            if raw:
                try:
                    self.raw = RawLog(f"{path}.raw", self.clock, raw_segment, raw_keep)
                except OSError:
                    self.file.close()
                    raise

    def add(self, kind: str, **fields) -> dict:
        """Never raises (the safety path logs): a file that cannot be written is closed and counted (`errors`); the ring keeps the event."""
        ev = {"t": round(self.clock.now(), 6), "kind": kind, **fields}
        with self.lock:
            self.ring.append(ev)
            if self.file is not None:
                try:
                    self.file.write(json.dumps(ev, default=str) + "\n")
                except Exception as e:  # noqa: BLE001 a full disk, a volume that went away (or a file closed under us)
                    self.errors += 1
                    self.failed = True
                    io_error("the event log", "cannot write", e)
                    try:
                        self.file.close()
                    except OSError:  # the file failed on the write above (said there): a close that fails too changes nothing
                        pass
                    self.file = None
            elif self.failed:
                self.errors += 1  # (after the first failure: counted, not said again)
        seen = self.observer
        if seen is not None:
            try:
                seen(ev)
            except Exception as e:  # noqa: BLE001 the safety path logs: an observer's failure is never the logger's
                jsonlog.event(_LOG, logging.ERROR, "observer_failed", f"host.link: the event log's observer failed: {e!r}")
        return ev

    def pin_raw(self, name: str) -> list[str]:
        """The raw log's segments kept past rotation (see `pin`); [] without a raw log. Never raises."""
        try:
            return [] if self.raw is None else pin(self.raw, name)
        except Exception as e:  # noqa: BLE001 the safety path logs
            self.add("pin_failed", error=repr(e))
            return []

    def health(self) -> dict:
        """What the logs lost: events not in the file after a write error, raw records dropped (queue full or file gone)."""
        with self.lock:
            log_errors = self.errors
        raw = self.raw
        return {"log_errors": log_errors, "raw_dropped": 0 if raw is None else raw.dropped_count()}

    def events(self, kind: str | None = None) -> list:
        with self.lock:
            return [e for e in self.ring if kind is None or e["kind"] == kind]

    def close(self) -> None:
        with self.lock:
            if self.file is not None:
                try:
                    self.file.close()
                except OSError:  # closing at shutdown: a file that failed was said when it failed
                    pass
                self.file = None
        if self.raw is not None:
            self.raw.close()
