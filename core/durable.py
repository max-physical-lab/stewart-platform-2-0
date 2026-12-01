"""The one atomic-replace writer: a whole file written to a hidden temporary file in its directory, flushed to the platter, then renamed over
the target (a reader sees the old file or the new one, never half). Every production file written this way goes through AtomicWriter,
write_file or replace_file: records that are safety, calibration or run evidence (the calibration file and its history, the stage ladder,
the last-pose reference, tapes, board and accept records, the bench's npz and json), build products (fullsync=False), and the owner note.

The one deliberate exception is calhist.append_index: an append-only log with a torn-tail repair, where an append plus fsync is the right
pattern (a rename would rewrite the whole log for each row). tests/test_durable.py scans for any other rename over a file.

stdlib only: the shell tools and the real-machine path both import it.
"""

from __future__ import annotations

import fcntl
import os
import stat
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import IO, BinaryIO

DEFAULT_MODE = 0o644  # a new file's mode; an existing target keeps its own


def _flush(fd: int, *, full: bool) -> None:
    """Push a file's bytes to the platter: F_FULLFSYNC on macOS (fsync alone does not reach it), fsync elsewhere or when refused."""
    f_full = getattr(fcntl, "F_FULLFSYNC", None)
    if full and f_full is not None:
        try:
            fcntl.fcntl(fd, f_full)
            return
        except OSError:  # a filesystem that refuses it (exFAT): the fsync below
            pass
    os.fsync(fd)


def fsync_dir(path: Path, *, full: bool = True) -> None:
    """Sync a directory, so a rename in it survives power loss. F_FULLFSYNC where it is accepted, else fsync (exFAT refuses the former)."""
    fd = os.open(path, os.O_RDONLY)
    try:
        _flush(fd, full=full)
    finally:
        os.close(fd)


class AtomicWriter:
    """A whole file being written: `f` is a binary temporary file (mkstemp, O_EXCL, hidden, beside the target). commit() flushes it, puts it
    at the target (os.replace over the old one; with `exclusive`, os.link: FileExistsError if the target is there, never replaced) and syncs
    the directory when `fullsync`. abort() removes the temporary. A new file gets DEFAULT_MODE; an existing target's mode is kept."""

    def __init__(self, path: str | Path, *, fullsync: bool = True, exclusive: bool = False):
        self.path = Path(path)
        self.fullsync, self.exclusive = fullsync, exclusive
        fd, name = tempfile.mkstemp(dir=self.path.parent, prefix=f".{self.path.name}.", suffix=".tmp")
        self._tmp: Path | None = Path(name)
        self.f: BinaryIO = os.fdopen(fd, "wb")
        try:
            mode = stat.S_IMODE(self.path.stat().st_mode)
        except FileNotFoundError:
            mode = DEFAULT_MODE
        os.chmod(name, mode)  # (mkstemp makes it 0600)

    def commit(self) -> None:
        if self._tmp is None:
            raise ValueError(f"{self.path}: the write was already committed or aborted")
        try:
            self.f.flush()
            _flush(self.f.fileno(), full=self.fullsync)
            self.f.close()
            if self.exclusive:
                os.link(self._tmp, self.path)  # atomic create: FileExistsError when the target exists (needs hard links: not exFAT)
            else:
                os.replace(self._tmp, self.path)
        finally:
            self.f.close()
            self._tmp.unlink(missing_ok=True)
            self._tmp = None
        if self.fullsync:
            fsync_dir(self.path.parent)

    def abort(self) -> None:
        self.f.close()
        if self._tmp is not None:
            self._tmp.unlink(missing_ok=True)
            self._tmp = None


def write_file(path: str | Path, write: Callable[[IO[bytes]], object], *, fullsync: bool = True, exclusive: bool = False) -> None:
    """Write a whole file: `write` fills the temporary file (streamed: a large tape is never held in memory), then AtomicWriter commits it."""
    w = AtomicWriter(path, fullsync=fullsync, exclusive=exclusive)
    try:
        write(w.f)
    except BaseException:
        w.abort()
        raise
    w.commit()


def replace_path(src: str | Path, dest: str | Path, *, fullsync: bool = True) -> None:
    """Put a file (or directory) that is already complete at `dest`: a producer wrote it beside `dest` (a CAD export) and nothing else
    is in it yet. os.replace over `dest`, the bytes flushed first and the directory synced when `fullsync`."""
    if fullsync:
        fd = os.open(src, os.O_RDONLY)
        try:
            _flush(fd, full=True)
        finally:
            os.close(fd)
    os.replace(src, dest)
    if fullsync:
        fsync_dir(Path(dest).parent)


def replace_file(path: str | Path, data: bytes, *, fullsync: bool = True, exclusive: bool = False) -> None:
    """Write `data` over `path` (write_file with the bytes in hand)."""
    write_file(path, lambda f: f.write(data), fullsync=fullsync, exclusive=exclusive)


__all__ = ["AtomicWriter", "DEFAULT_MODE", "fsync_dir", "replace_file", "replace_path", "write_file"]
