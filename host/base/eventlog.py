"""What the real link records (lessons-from-1.0 E: everything kept, nothing filtered; analysis reads the files).

`EventLog`: what happened on the link, in order: a ring in memory and, with a path, one JSON object a line.
Thread-safe: `add(kind, **fields)` stamps the event with the link clock. With `raw=True` (and a path) it also owns
a `RawLog` beside it (`<path>.raw.<n>...`), which `close()` closes.

`RawLog`: every byte that crossed the wire, with its direction and link time: the TARGETs and POWER/CONFIG frames
written (`down`, the exact frame) and what was read (`up`, the chunk as the pipe gave it, garbage included). Records
are  <t f64, dir u8, n u32> + n bytes, appended to segment files of at most `segment` bytes. This log deletes nothing (#1002).
This module is the one compressor of a link log: the segment being written is `<path>.raw.<n>.part` (locked; the backup and
the retention skip `*.part`, so no disk ever gets a half segment), a closed one is `<path>.raw.<n>.gz`, proven to read back to
the same bytes before the `.part` goes. A writer that died leaves its `.part`; the next one opened in the folder seals it.
What leaves the disk is decided by the ops backup and retention (deploy/ops.json), only after the offload disk holds a copy
with the same hash. `segments`/`read_raw(path)` read both disks: retention moves a log's segments one at a time.
`read_raw(path)` yields (t, dir, bytes) in order.
Link time is not wall time: the event log of a raw log carries a `clock` line at each segment's opening (`t` on this log's clock, UTC `wall`,
`mono`, link seconds per second `scale`); `wall_time` maps with them (#1067; a log from before has only its name's stamp, to the second). When
the rtcore daemon writes the raw log, its records are on the daemon's link time, and the line has that too (`link_t`, #1892).
"""

from __future__ import annotations

import fcntl
import gzip
import json
import logging
import os
import queue
import re
import shutil
import struct
import threading
import time
from collections import deque
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any, Iterator

from core import durable, storage
from host import jsonlog
from host.base.clock import Clock

HEAD = struct.Struct("<dBI")
DOWN, UP = 0, 1
SEGMENT = 32 << 20


BATCH = 512  # records the raw writer joins into one write at most
QUEUE = 8192  # records the raw writer may be behind by (~4 s of a streaming link) before it drops, counted
EVENT_QUEUE = 4096  # event lines the event log's writer may be behind by (events are tens a second, so a disk stalled for minutes) before it drops, counted
CLOSE_WAIT = 5.0  # s a log's close waits for its writer, once to hand it the end and once to join it: a writer still stuck then is abandoned, its queue counted


_LOG = logging.getLogger("host.link")


def io_error(owner: str, what: str, e: Exception) -> None:
    """The one error line a log that cannot write says (a log never raises into the safety path: see `Log`). The counts (errors,
    dropped) record the same drop when the stderr is gone too."""
    try:
        jsonlog.event(
            _LOG,
            logging.ERROR,
            "log_write_failed",
            f"host.link: {owner} {what}: {e!r}; its records are counted as dropped from here on",
            owner=owner,
        )
    except OSError:  # the stderr is gone: the counts record the drop
        pass


def _abandon(q: queue.Queue[Any], counted: Callable[[int], None], owner: str, noun: str) -> None:
    """A writer stuck in a write that did not end within CLOSE_WAIT: drain `q`, count what was queued (`counted` adds it under the owner's lock), leave
    a sentinel so the writer ends when its disk answers, and say the loss once. The writer's in-flight batch is not counted: it reaches its file when
    the disk answers."""
    lost = 0
    while True:
        try:
            lost += q.get_nowait() is not None
        except queue.Empty:
            break
    counted(lost)
    try:
        q.put_nowait(None)
    except queue.Full:  # (a producer filled the room meanwhile: what it queued is the writer's to find when it wakes; close does not wait for it)
        pass
    if lost:
        io_error(owner, f"stuck: {lost} queued {noun} not written", OSError("writer did not end within close"))


def seal(seg: Path, level: int = 1) -> None:
    """A finished segment (`<n>.part`, or a plain `<n>` an older writer left) -> `<n>.gz` with its mtime. The `.gz` is read back
    and compared before the original goes; a failure keeps the original. Level 1 on the live host: 4.2x, 0.15 s of CPU for 32 MB."""
    dst = seg.with_name(f"{seg.name.removesuffix('.part')}.gz")
    tmp = dst.with_name(f"{dst.name}.part")
    try:
        data = seg.read_bytes()
        with open(tmp, "wb") as f:
            f.write(gzip.compress(data, level))
            f.flush()
            os.fsync(f.fileno())
        if gzip.decompress(tmp.read_bytes()) != data:
            raise OSError("the compressed copy does not read back to the same bytes")
        shutil.copystat(seg, tmp)
        durable.replace_path(tmp, dst, fullsync=False)  # fsynced above, before the read-back
        seg.unlink()
    except OSError as e:
        io_error("the raw log", f"cannot compress {seg.name}", e)


def sweep(directory: Path) -> None:
    """Seal the segments a dead writer left open in `directory`: a `*.raw.<n>.part` nobody holds the lock of. An empty one stays
    (a writer that has just created it has not locked it yet, and writes nothing before it does)."""
    for part in directory.glob("*.raw.*.part"):
        if not re.search(r"\.raw\.\d+\.part$", part.name):
            continue
        try:
            with open(part, "rb") as held:
                fcntl.flock(held, fcntl.LOCK_EX | fcntl.LOCK_NB)
                if os.fstat(held.fileno()).st_size:
                    seal(part)
        except OSError:  # a live writer holds it, or it went since it was listed
            continue


class RawLog:
    """Records are queued (never blocks the tick: a rotation or a slow disk costs the writer thread, not a TARGET) and written by
    one thread. `add` never raises: a full queue drops the record (`dropped`), a write error (`errors`, the first one on stderr)
    closes the file and every later record is dropped. `close()` writes what is queued first, or counts in `dropped` (and says
    once) what a writer stuck past the wait left queued."""

    def __init__(
        self,
        path: str | Path,
        clock: Clock,
        segment: int = SEGMENT,
        queued: int = QUEUE,
        opened: Callable[[int], None] | None = None,
    ):
        """`opened(n)`: told each segment as it opens (never raises)."""
        self.base = Path(path)
        self.clock = clock
        self.segment = segment
        self.opened = opened
        self.base.parent.mkdir(parents=True, exist_ok=True)
        self.file, self.size, self.n = None, 0, 0
        self._count_lock = threading.Lock()  # leaf lock: guards `dropped` and `errors` across producers and writer
        self.dropped = self.errors = 0
        old = segments(self.base)
        self.n = (
            max((number(self.base, p.name) or 0 for p in old), default=-1) + 1
        )  # (a restart appends new segments after the old ones)
        self.packers: list[
            threading.Thread
        ] = []  # the closed segments being compressed, off the writer: the queue holds only ~4 s
        self._rotate()
        self._pack(sweep, self.base.parent)
        self.q: queue.Queue = queue.Queue(queued)
        self.thread = threading.Thread(target=self._run, name="raw-log", daemon=True)
        self.thread.start()

    def _rotate(self) -> None:
        self._seal()
        self.path = self.base.with_name(f"{self.base.name}.{self.n}.part")
        self.file, self.size = open(self.path, "wb", buffering=0), 0
        fcntl.flock(self.file, fcntl.LOCK_EX)  # (held until closed: `sweep` in another process leaves it alone)
        if self.opened is not None:
            self.opened(self.n)
        self.n += 1

    def _seal(self) -> None:
        """Close the open segment and have it compressed."""
        if self.file is None:
            return
        self.file.close()
        self._pack(seal, self.path)
        self.file = None

    def _pack(self, work: Callable[[Path], None], path: Path) -> None:
        packer = threading.Thread(target=work, args=(path,), name="raw-gzip")
        packer.start()
        self.packers = [p for p in self.packers if p.is_alive()] + [packer]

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
                chunk, size = (
                    [],
                    0,
                )  # (the next write starts a segment: _write rotates, r alone being past this one's end)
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
            except (
                OSError
            ):  # the file failed on the write above (its error is said there): a close that fails too changes nothing
                pass
            self.file = None

    def down(self, data: bytes) -> None:
        self.add(DOWN, data)

    def up(self, data: bytes) -> None:
        self.add(UP, data)

    def close(self) -> None:
        if self.thread.is_alive():
            try:
                self.q.put(
                    None, timeout=CLOSE_WAIT
                )  # (waits only while the writer is behind: close is not on the tick)
            except queue.Full:
                pass
            self.thread.join(CLOSE_WAIT)
            if self.thread.is_alive():

                def counted(n: int) -> None:
                    with self._count_lock:
                        self.dropped += n

                _abandon(self.q, counted, "the raw log", "record(s)")
        if not self.thread.is_alive():  # (a stuck writer still writes into the segment: sealing now would pack it mid-write; it stays a `.part` for the next sweep)
            try:
                self._seal()
            except OSError:  # close after a failed write (said where it failed): nothing more to record
                self.file = None
        for packer in self.packers:
            packer.join(5.0)


def number(base: Path, name: str) -> int | None:
    """The segment number a file name of the log `base` carries; None: not one of its segments."""
    n = name[len(base.name) + 1 :].removesuffix(".gz").removesuffix(".part")
    return int(n) if name.startswith(f"{base.name}.") and n.isdigit() else None


def segments(base: str | Path) -> list[Path]:
    """The raw log's segment files, oldest first, wherever retention left each: the folder of `base` and its twin on the other disk
    (core.storage). Of two copies of one segment the `.gz` is read (it is the whole segment), else the longer plain one."""
    base = Path(base)
    found: dict[int, Path] = {}
    for folder in (base.parent, *storage.twins(base.parent)):
        for p in folder.glob(f"{base.name}.*"):
            n = number(base, p.name)
            if n is not None and (n not in found or _rank(p) > _rank(found[n])):
                found[n] = p
    return [found[n] for n in sorted(found)]


def _rank(seg: Path) -> tuple[bool, int]:
    try:
        return seg.suffix == ".gz", seg.stat().st_size
    except OSError:  # sealed since it was listed
        return False, -1


def _read(seg: Path) -> bytes:
    try:
        data = seg.read_bytes()
    except FileNotFoundError:  # sealed since it was listed
        seg = seg.with_name(f"{seg.name.removesuffix('.part')}.gz")
        data = seg.read_bytes()
    return gzip.decompress(data) if seg.suffix == ".gz" else data


def read_raw(base: str | Path) -> Iterator[tuple[float, int, bytes]]:
    base = Path(base)
    segs = segments(base)
    moved = {n for name in storage.moved(base.parent) if (n := number(base, name)) is not None}
    if lost := sorted(moved - {number(base, p.name) for p in segs}):  # (a partial replay would read as a quiet link)
        raise FileNotFoundError(
            f"{base}: segments {lost[:5]} were moved to the offload disk and are not readable: mount it, or run on felix"
        )
    for seg in segs:
        data = _read(seg)
        at = 0
        while at + HEAD.size <= len(data):
            t, direction, n = HEAD.unpack_from(data, at)
            at += HEAD.size
            if at + n > len(data):
                break  # (the last record of a crashed host: cut)
            yield t, direction, data[at : at + n]
            at += n


def wall_time(events: list[dict], t: float, raw: bool = False) -> float | None:
    """`t` as UTC epoch seconds, from the event log's last `clock` line at or before `t` (else its first); None: it has none. `t` is a row's of
    this log or, with `raw`, a raw record's (`read_raw`). A daemon's log from before its lines had `link_t` has the raw records' time in `t`:
    there a row comes out late by what the hub started before the daemon (0.5 to 2.2 s on REAL, #1892)."""
    anchors = [
        (e.get("link_t", e["t"]) if raw else e["t"], e["wall"], e["scale"]) for e in events if e.get("kind") == "clock"
    ]
    if not anchors:
        return None
    at, wall, scale = next((a for a in reversed(anchors) if a[0] <= t), anchors[0])
    return wall + (t - at) / scale


def firmware_id(row: dict) -> str:
    """The image a `firmware` row names."""
    return f"0x{row['fw']:08X}"


def first_firmware(events: list[dict]) -> str | None:
    """The first image a log names, which its rows before that line are of too: the daemon tells the state it found the board in before its first
    telemetry, and the `firmware` row is written from the telemetry. None: it names none."""
    return next((firmware_id(e) for e in events if e.get("kind") == "firmware"), None)


def raw_time(events: list[dict], t: float) -> float:
    """A row's `t` on the clock of the raw records (`read_raw`), from the event log's last `clock` line with a `link_t` at or before `t` (else its
    first). `t` itself where no line has one: the log's own writer kept the raw log, or the log does not say the two clocks apart (#1892)."""
    anchors = [e for e in events if e.get("kind") == "clock" and "link_t" in e]
    if not anchors:
        return t
    at = next((a for a in reversed(anchors) if a["t"] <= t), anchors[0])
    return at["link_t"] + (t - at["t"])


class EventLog:
    """The ring keeps every event; the file is written by one thread from a bounded queue, so `add` (called from the link's tick and reader, under
    no lock of the caller's) never waits on the disk: a stalled volume costs the writer thread, not a TARGET or a STATUS (#1127). A line the queue
    has no room for, or the file could not take, is counted (`errors`), as are all lines after a write error. `close()` writes what is queued."""

    calib_rev: int | None = None  # the rev its last `calibration` line named

    def __init__(
        self,
        path: str | Path | None = None,
        clock: Clock | None = None,
        keep: int = 5000,
        raw: bool = False,
        raw_segment: int = SEGMENT,
        raw_by_daemon: bool = False,  # the rtcore daemon writes the raw log (`--raw-base`): this process writes none (#1319)
    ):
        if clock is None:
            clock = Clock()
        self.clock, self.ring, self.lock = clock, deque(maxlen=keep), threading.Lock()
        self.file: IO[str] | None = None  # the event file (its one writer is `_write_loop`); None: none, or it failed
        self.raw, self.errors, self.failed = None, 0, False
        # the base the daemon writes this session's raw log under (rtcore `--raw-base`); None: no daemon raw log
        self.raw_base: str | None = None
        self.q: queue.Queue[str | None] = queue.Queue(
            EVENT_QUEUE
        )  # (the lines the writer thread has yet to write; empty with no file)
        self.thread: threading.Thread | None = None
        self.observer: Callable[[dict], None] | None = (
            None  # one callback(ev) told every event after it is kept (a session recording's tee: host/served/realsessionrec.py); never raises out
        )
        if path is not None:
            Path(path).parent.mkdir(parents=True, exist_ok=True)
            self.file = open(path, "a", buffering=1)
            self.thread = threading.Thread(target=self._write_loop, name="event-log", daemon=True)
            self.thread.start()
            if raw and raw_by_daemon:
                self.raw_base = f"{path}.raw"
            elif raw:
                try:
                    self.raw = RawLog(f"{path}.raw", self.clock, raw_segment, opened=self._anchor)
                except OSError:
                    self.file.close()
                    raise

    def _anchor(self, segment: int) -> None:
        """The pair that ties link time to the wall clock, one a raw segment (#1067)."""
        self.add("clock", wall=time.time(), mono=time.monotonic(), scale=self.clock.scale, segment=segment)

    def calibration(self, calib) -> None:
        """A `calibration` line when the session takes another rev, its opening one first: a shadow replay switches its zeros at these times
        (#1063). A calibration built in code has no rev, so none: nothing a replay could look up."""
        if (rev := calib.rev) != self.calib_rev:
            self.calib_rev = rev
            self.add("calibration", rev=rev, warnings=list(calib.warnings))

    def add(self, kind: str, **fields) -> dict:
        """Never raises, never waits on the disk (the safety path logs): the ring keeps the event; a file that cannot be written is closed and counted
        (`errors`), and so is a line the writer is too far behind to take."""
        ev = {"t": round(self.clock.now(), 6), "kind": kind, **fields}
        with self.lock:
            self.ring.append(ev)
            if self.file is not None:
                try:
                    self.q.put_nowait(json.dumps(ev, default=str) + "\n")
                except queue.Full:
                    self.errors += 1  # (the disk is stalled: this line is in the ring only)
                except Exception as e:  # noqa: BLE001 an event that cannot be written as JSON: counted, the writer is untouched
                    self.errors += 1
                    io_error("the event log", "cannot encode an event", e)
            elif self.failed:
                self.errors += 1  # (after the first failure: counted, not said again)
        seen = self.observer
        if seen is not None:
            try:
                seen(ev)
            except Exception as e:  # noqa: BLE001 the safety path logs: an observer's failure is never the logger's
                jsonlog.event(
                    _LOG, logging.ERROR, "observer_failed", f"host.link: the event log's observer failed: {e!r}"
                )
        return ev

    def health(self) -> dict:
        """What the logs lost: events not in the file after a write error, raw records dropped (queue full or file gone)."""
        with self.lock:
            log_errors = self.errors
        raw = self.raw
        return {"log_errors": log_errors, "raw_dropped": 0 if raw is None else raw.dropped_count()}

    def events(self, kind: str | None = None) -> list[dict[str, Any]]:
        with self.lock:
            return [e for e in self.ring if kind is None or e["kind"] == kind]

    def _write_loop(self) -> None:
        """The file's one writer: whole batches of queued lines, one write each. A write error closes the file (said once, the rest counted)."""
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
            lines = [x for x in batch if x is not None]
            file = self.file
            if file is None or not lines:
                with self.lock:
                    self.errors += len(lines)
                continue
            try:
                file.write("".join(lines))
            except Exception as e:  # noqa: BLE001 a full disk, a volume that went away (or a file closed under us)
                with self.lock:
                    self.errors += len(lines)
                    self.failed = True
                    self.file = None
                io_error("the event log", "cannot write", e)
                try:
                    file.close()
                except (
                    OSError
                ):  # the file failed on the write above (said there): a close that fails too changes nothing
                    pass

    def close(self) -> None:
        thread = self.thread
        if thread is not None and thread.is_alive():
            try:
                self.q.put(
                    None, timeout=CLOSE_WAIT
                )  # (waits only while the writer is behind: close is not on the tick)
            except queue.Full:
                pass
            thread.join(CLOSE_WAIT)
            if thread.is_alive():

                def counted(n: int) -> None:
                    with self.lock:
                        self.errors += n

                _abandon(self.q, counted, "the event log", "line(s)")
        with self.lock:
            file, self.file = self.file, None
        if file is not None and (thread is None or not thread.is_alive()):
            try:
                file.close()
            except OSError:  # closing at shutdown: a file that failed was said when it failed
                pass
        if self.raw is not None:
            self.raw.close()
