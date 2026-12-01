"""The one durable file writer: a whole file replaced through a temporary file, flushed to the platter, then renamed over the old one.

Used by every record that is safety or calibration evidence (the calibration file and its history, the stage ladder, the last-pose
reference). stdlib only: the shell tools and the real-machine path both import it.
"""

from __future__ import annotations

import fcntl
import os
from pathlib import Path


def fsync_dir(path: Path) -> None:
    """fsync a directory, so a rename in it survives power loss."""
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def replace_file(path: Path, data: bytes, *, fullsync: bool = True) -> None:
    """Write `data` over `path` through a temporary file and os.replace (a reader sees the old file or the new one, never half).
    `fullsync` (the default): the bytes and the rename reach the platter (macOS: fsync alone does not, F_FULLFSYNC does; Linux has none)."""
    tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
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
