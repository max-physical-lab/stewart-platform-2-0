"""Arrays a process builds and never writes, kept on disk once and mapped read-only by every process that wants the same ones.

A hub runs one motion-space engine in each of several processes (its main, the wall gate, the planner); each built the same ~200 MB
of triangle trees (space/drift.py) in ~3 s, in memory of its own. Mapped from one file, the pages are the page cache's (clean, file
backed): shared by every process and not in any one's footprint, and the build runs once per machine and input.

A set is named by what makes it: the code that builds it (source/jitcache.py key: the owner's import closure, as this process runs
it; the owner is the module that holds the recipe, so the closure covers the recipe, its kernels and this file), the toolchain its
kernels compile with (source/jitdir.py TOOLCHAIN) and its inputs' bytes, shapes and dtypes. Where the code's key cannot be known (a
source changed under this running process), or the cache cannot be written (no permission, a full disk), the arrays are built in
memory and not shared. Every array handed out is read-only, from the disk or not, so a kernel that writes one fails the same way in
every process (numba refuses at typing). build() returns arrays of its own: in memory they are frozen as views, not copied, so
an array build() also holds elsewhere could still be written through that other name.

A set is a directory of .npy files written by the building process into a temporary directory, flushed to the medium, and renamed into place: a
reader sees a whole set or none, after a crash too. One build per set at a time across processes (flock): the others wait, then map
it. SP2_ARRAY_CACHE moves the cache (default ~/.cache/sp2-arrays). A set costs seconds to build again, so each build drops the sets no
process mapped for GC_DAYS (`uv run python -m source.arrays gc [days]` by hand); a process holding a dropped set's files keeps
reading them (POSIX), and one that loses the race between reading a set and its drop builds it again."""

from __future__ import annotations

import errno
import fcntl
import hashlib
import logging
import os
import shutil
import sys
import tempfile
import time
from collections.abc import Callable, Iterable
from pathlib import Path

import numpy as np

from source.jitcache import key as source_key
from source.jitdir import TOOLCHAIN

GC_DAYS = 1.0  # a set not mapped for this long is dropped at the next build (rebuilding one costs seconds)
_LOG = logging.getLogger("source.arrays")
_UNSUPPORTED = (errno.ENOTTY, errno.ENOTSUP, errno.EINVAL)  # F_FULLFSYNC refused by the file system, not failed by the device


def cache_dir() -> Path:
    return Path(os.environ.get("SP2_ARRAY_CACHE") or Path.home() / ".cache" / "sp2-arrays")


def name(kind: str, owner: str, inputs: Iterable[np.ndarray]) -> str | None:
    """The set's name: kind, the owner's code, the toolchain, the inputs (None: the code's source cannot be known)."""
    code = source_key(owner)
    if code is None:
        return None
    h = hashlib.sha256(f"{kind}\0{code}\0{TOOLCHAIN}".encode())
    for a in inputs:
        a = np.require(a, requirements="C")
        h.update(f"\0{a.dtype.str}{a.shape}".encode())
        h.update(a.reshape(-1).view(np.uint8))
    return f"{kind}-{h.hexdigest()[:32]}"


def shared(kind: str, owner: str, inputs: Iterable[np.ndarray], build: Callable[[], tuple[np.ndarray, ...]]) -> tuple[np.ndarray, ...]:
    """build()'s arrays, read-only: mapped from the cache (built there first if the set is not), in memory where the code is unknown
    or the cache cannot be written. owner: the file whose import closure is the recipe and its code; inputs: every array build() reads."""
    n = name(kind, owner, inputs)
    if n is None:
        return _frozen(build())
    out = cache_dir() / n
    try:
        return _load(out)
    except FileNotFoundError:  # (not there: built below)
        pass
    except (OSError, ValueError) as e:  # there and not loading: built again, once, saying why
        _LOG.warning("source/arrays.py: %s does not load (%s): building it again", out.name, e)
    lock = None
    try:
        out.parent.mkdir(parents=True, exist_ok=True)
        lock = open(str(out) + ".lock", "w")  # (held for the build: closed by the with below)
        fcntl.flock(lock, fcntl.LOCK_EX)  # one build per set at a time, across processes (a file system without locks: in memory)
    except OSError as e:
        if lock is not None:
            lock.close()
        _LOG.warning("source/arrays.py: the cache %s cannot be written (%s): %s built in memory", out.parent, e, kind)
        return _frozen(build())
    with lock:
        try:
            return _load(out)  # (another process built it while this one waited)
        except (OSError, ValueError):
            shutil.rmtree(out, ignore_errors=True)
        made = build()
        try:
            _save(out, made)
        except OSError as e:
            _LOG.warning("source/arrays.py: %s cannot be saved (%s): built in memory", out.name, e)
            return _frozen(made)
    gc(GC_DAYS)
    return _load(out)  # (a fresh set that does not load raises here: no build loop)


def _frozen(arrays: tuple[np.ndarray, ...]) -> tuple[np.ndarray, ...]:
    out = tuple(np.require(a, requirements="C").view() for a in arrays)  # (a view: the builder's own array stays as it was)
    for a in out:
        a.flags.writeable = False
    return out


def _save(out: Path, arrays: tuple[np.ndarray, ...]) -> None:
    """The set in place, durable (raises before the rename: nothing in place). After the rename only the rename's own durability is
    left: a failure there is said and the set kept (it is whole; a crash may undo the rename, never half of it)."""
    tmp = Path(tempfile.mkdtemp(prefix=".tmp-", dir=out.parent))
    try:
        for i, a in enumerate(arrays):
            _synced(tmp / f"{i}.npy", lambda f, a=a: np.save(f, np.require(a, requirements="C"), allow_pickle=False))
        _synced(tmp / "count", lambda f: f.write(str(len(arrays)).encode()))
        _durable(tmp)
        tmp.rename(out)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    try:
        _durable(out.parent)
    except OSError as e:
        _LOG.warning("source/arrays.py: %s is in place but its rename may not survive a crash (%s)", out.name, e)


def _synced(path: Path, write: Callable) -> None:
    with open(path, "wb") as f:
        write(f)
        f.flush()
        _flush(f.fileno())


def _durable(d: Path) -> None:
    fd = os.open(d, os.O_RDONLY)
    try:
        _flush(fd)
    finally:
        os.close(fd)


def _flush(fd: int) -> None:
    """To the medium: on macOS fsync leaves the drive's cache unflushed (F_FULLFSYNC flushes it); elsewhere fsync."""
    full = getattr(fcntl, "F_FULLFSYNC", None)
    if full is not None:
        try:
            fcntl.fcntl(fd, full)
            return
        except OSError as e:
            if e.errno not in _UNSUPPORTED:  # (a device error: raised, the set is not kept; fsync would hide it)
                raise
    os.fsync(fd)  # (a file system that does not take F_FULLFSYNC)


def _load(out: Path) -> tuple[np.ndarray, ...]:
    count = int((out / "count").read_text())
    arrays = tuple(np.asarray(np.load(out / f"{i}.npy", mmap_mode="r", allow_pickle=False)) for i in range(count))
    try:
        os.utime(out)  # mapped now (`gc`'s clock)
    except OSError:
        pass  # (a cache this process may not touch: it still maps)
    return arrays


def gc(days: float = GC_DAYS) -> int:
    """Drop the sets no process mapped for `days`, and what a killed build left (a temporary) a day old -> how many sets.
    The lock files stay (empty; removing one another process holds would split the lock)."""
    gone, now, d = 0, time.time(), cache_dir()
    for s in d.glob("*"):
        if not s.is_dir():
            continue
        if _older(s, now - (86400 if s.name.startswith(".tmp-") else days * 86400)):
            shutil.rmtree(s, ignore_errors=True)
            gone += not s.name.startswith(".tmp-")
    return gone


def _older(f: Path, cutoff: float) -> bool:
    try:
        return f.stat().st_mtime < cutoff
    except FileNotFoundError:  # (another process dropped it meanwhile)
        return False


if __name__ == "__main__":
    if sys.argv[1:2] != ["gc"] or len(sys.argv) > 3:
        sys.exit("usage: uv run python -m source.arrays gc [days]")
    print(f"source/arrays.py: {gc(float(sys.argv[2]) if len(sys.argv) > 2 else GC_DAYS)} sets dropped")
