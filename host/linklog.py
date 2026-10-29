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
import struct
import threading
from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING, Iterator

from . import wire

if TYPE_CHECKING:
    from .linkio import Clock

HEAD = struct.Struct("<dBI")
DOWN, UP = 0, 1
SEGMENT = 32 << 20
KEEP = 16


class RawLog:
    def __init__(self, path: str | Path, clock: Clock, segment: int = SEGMENT, keep: int = KEEP):
        self.base, self.clock, self.segment, self.keep = Path(path), clock, segment, keep
        self.base.parent.mkdir(parents=True, exist_ok=True)
        self.lock, self.file, self.size, self.n = threading.Lock(), None, 0, 0
        old = segments(self.base)
        self.n = int(old[-1].suffix[1:]) + 1 if old else 0  # (a restart appends new segments after the old ones)
        self._rotate()

    def _rotate(self) -> None:
        if self.file is not None:
            self.file.close()
        self.file, self.size = open(self.base.with_name(f"{self.base.name}.{self.n}"), "wb", buffering=0), 0
        self.n += 1
        for old in segments(self.base)[:-self.keep]:
            old.unlink(missing_ok=True)

    def add(self, direction: int, data: bytes) -> None:
        rec = HEAD.pack(self.clock.now(), direction, len(data)) + data
        with self.lock:
            if self.file is None:
                return
            if self.size + len(rec) > self.segment and self.size:
                self._rotate()
            self.file.write(rec)  # (unbuffered: a crashed host loses nothing it had written)
            self.size += len(rec)

    def down(self, data: bytes) -> None:
        self.add(DOWN, data)

    def up(self, data: bytes) -> None:
        self.add(UP, data)

    def close(self) -> None:
        with self.lock:
            if self.file is not None:
                self.file.close()
                self.file = None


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
            yield t, direction, data[at:at + n]
            at += n


def replay(base: str | Path) -> Iterator[tuple[float, int, object]]:
    decoders = {DOWN: wire.Decoder(), UP: wire.Decoder()}
    for t, direction, data in read_raw(base):
        for msg in decoders[direction].feed(data):
            yield t, direction, msg


class EventLog:
    def __init__(self, path: str | Path | None = None, clock: Clock | None = None, keep: int = 5000, raw: bool = False,
                 raw_segment: int = SEGMENT, raw_keep: int = KEEP):
        if clock is None:
            from .linkio import Clock  # noqa: PLC0415 — linkio re-exports this module's classes: it cannot be imported at the top
            clock = Clock()
        self.clock, self.ring, self.lock = clock, deque(maxlen=keep), threading.Lock()
        self.file, self.raw = None, None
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
        ev = {"t": round(self.clock.now(), 6), "kind": kind, **fields}
        with self.lock:
            self.ring.append(ev)
            if self.file is not None:
                self.file.write(json.dumps(ev, default=str) + "\n")
        return ev

    def events(self, kind: str | None = None) -> list:
        with self.lock:
            return [e for e in self.ring if kind is None or e["kind"] == kind]

    def close(self) -> None:
        with self.lock:
            if self.file is not None:
                self.file.close()
                self.file = None
        if self.raw is not None:
            self.raw.close()
