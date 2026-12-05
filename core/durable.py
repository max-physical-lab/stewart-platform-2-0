"""The one atomic writer for a WHOLE document: a file written to a hidden temporary file in its directory, flushed to the platter, then
renamed over the target (a reader sees the old file or the new one, never half). Whole-document evidence and calibration files go through
AtomicWriter, write_file or replace_file: the calibration file and its history, the stage ladder, the last-pose reference, board
records, the bench's npz and json, the owner note. Regenerable build products go through them too, with fullsync=False.

STREAMING writers are the deliberate exceptions: they append as they go, so a crash keeps every record written before it (a rename at the
end would lose the whole stream). They are not whole-document writes, and each keeps its own flush discipline:
  - host/tapes/tape.py RunWriter: the run tape, created exclusively at start, one line appended and flushed at a time;
  - host/link/linklog.py: the raw link log, appended by its writer thread (rotated by size);
  - vision/camd.py rows.jsonl: one row per frame, appended;
  - host/cal/calhist.py append_index: an append-only log with a torn-tail repair, an append plus fsync (a rename would rewrite the log per row).
tests/test_durable.py scans production code for any rename over a file outside this module.

stdlib only: the shell tools and the real-machine path both import it.
"""

from __future__ import annotations

import errno
import fcntl
import os
import stat
import tempfile
from collections.abc import Callable
from pathlib import Path
from typing import IO, BinaryIO

DEFAULT_MODE = 0o644  # a new file's mode; an existing target keeps its own
_NO_FULLSYNC = {errno.ENOTTY, errno.EINVAL, errno.ENOTSUP}  # F_FULLFSYNC refused by the filesystem (exFAT): fsync instead; any other error raises


def _flush(fd: int, *, full: bool) -> None:
    """Push a file's bytes to the platter: F_FULLFSYNC on macOS (fsync alone does not reach it); fsync elsewhere, or where the filesystem
    refuses F_FULLFSYNC with one of _NO_FULLSYNC. Any other failure is the caller's (the write is not durable, so it must not pass)."""
    f_full = getattr(fcntl, "F_FULLFSYNC", None)  # (c) a platform constant: macOS only
    if full and f_full is not None:
        try:
            fcntl.fcntl(fd, f_full)
            return
        except OSError as e:
            if e.errno not in _NO_FULLSYNC:
                raise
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
        try:
            self.f: BinaryIO = os.fdopen(fd, "wb")
        except BaseException:
            os.close(fd)
            self._discard()
            raise
        try:
            try:
                mode = stat.S_IMODE(self.path.stat().st_mode)
            except FileNotFoundError:
                mode = DEFAULT_MODE
            os.chmod(name, mode)  # (mkstemp makes it 0600)
        except BaseException:  # the fd and the temporary never outlive a failed start
            self.f.close()
            self._discard()
            raise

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
        self._discard()

    def _discard(self) -> None:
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


def free_name(base: Path) -> Path:
    """`base`, or the first of `base`-2, `base`-3 … that does not exist (a trash folder named by a timestamp and a record, twice in a second)."""
    return next(d for d in (base, *(base.with_name(f"{base.name}-{n}") for n in range(2, 1000))) if not d.exists())


def move_all(files: list[Path], dest: Path, *, fullsync: bool = True) -> None:
    """Move `files` into the new folder `dest` (made here; FileExistsError when it is there), in order, each by an atomic rename (the folders
    are one volume: a move that cannot be one raises). When one fails, what was moved goes back, `dest` is removed and the error is raised:
    a set of files is never half moved, and nothing is unlinked."""
    dest.mkdir(parents=True)
    done: list[Path] = []
    try:
        for f in files:
            replace_path(f, dest / f.name, fullsync=fullsync)
            done.append(f)
    except BaseException:  # (an interrupt too: the set is never left half moved)
        for f in done:
            replace_path(dest / f.name, f, fullsync=fullsync)
        dest.rmdir()
        raise


__all__ = ["AtomicWriter", "DEFAULT_MODE", "free_name", "fsync_dir", "move_all", "replace_file", "replace_path", "write_file"]
