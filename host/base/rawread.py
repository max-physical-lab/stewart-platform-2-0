"""Reads a raw link log back (host/base/eventlog.py writes it): its segments from both disks, as retention moves them one at a time
(core/storage.py)."""

from __future__ import annotations

import gzip
from collections.abc import Iterator
from pathlib import Path

from core import storage
from host.base.eventlog import HEAD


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
