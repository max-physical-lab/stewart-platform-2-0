"""The one atomic-replace writer: a whole file written through a temporary file, flushed to the platter, then renamed over the old one.

Used by every record that is safety, calibration or run evidence (the calibration file and its history, the stage ladder, the last-pose
reference, the tapes, the board and accept records) and by the owner note. stdlib only: the shell tools and the real-machine path both
import it. No other module calls os.replace for a file it wrote (tests/test_durable.py pins the one implementation).
"""

from __future__ import annotations

import fcntl
import os
from collections.abc import Callable
from pathlib import Path
from typing import BinaryIO


def fsync_dir(path: Path) -> None:
    """fsync a directory, so a rename in it survives power loss."""
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def write_file(path: Path, write: Callable[[BinaryIO], object], *, fullsync: bool = True) -> None:
    """Write a whole file over `path`: `write` fills the temporary file (binary, streamed: a large tape is never held in memory), then it is
    os.replace'd over `path` (a reader sees the old file or the new one, never half). `fullsync` (the default): the bytes and the rename
    reach the platter (macOS: fsync alone does not, F_FULLFSYNC does; Linux has none). fullsync=False: atomic, not flushed (a note)."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "wb") as f:
            write(f)
            f.flush()
            if fullsync:
                full = getattr(fcntl, "F_FULLFSYNC", None)
                if full is not None:
                    fcntl.fcntl(f.fileno(), full)
                else:
                    os.fsync(f.fileno())
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)
    if fullsync:
        fsync_dir(path.parent)


def replace_file(path: Path, data: bytes, *, fullsync: bool = True) -> None:
    """Write `data` over `path` (write_file with the bytes in hand)."""
    write_file(path, lambda f: f.write(data), fullsync=fullsync)
