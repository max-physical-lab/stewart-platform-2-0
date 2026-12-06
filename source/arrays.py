"""Arrays a process builds and never writes, kept on disk once and mapped read-only by every process that wants the same ones.

A hub runs one motion-space engine in each of several processes (its main, the wall gate, the planner); each built the same ~200 MB
of triangle trees (space/drift.py) in ~3 s, in memory of its own. Mapped from one file, the pages are the page cache's (clean, file
backed): shared by every process and not in any one's footprint, and the build runs once per machine and input.

A set is named by what makes it: the code that builds it (source/jitcache.py key: the owner's import closure, as this process runs
it), the toolchain its kernels compile with (source/jitdir.py TOOLCHAIN) and its inputs' bytes, shapes and dtypes. Where the code's
key cannot be known (a source changed under this running process) the arrays are built in memory and not shared. Every array handed
out is read-only, from the disk or not, so a kernel that writes one fails the same way in every process (numba refuses at typing).

A set is a directory of .npy files written by the building process into a temporary directory and renamed into place: a reader sees
a whole set or none. One build per set at a time across processes (flock): the others wait, then map it. SP2_ARRAY_CACHE moves the
cache (default ~/.cache/sp2-arrays). A set costs seconds to build again, so each build drops the sets no process mapped for GC_DAYS
(`python -m source.arrays gc [days]` by hand); a process holding a dropped set's files keeps reading them (POSIX)."""

from __future__ import annotations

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


def cache_dir() -> Path:
    return Path(os.environ.get("SP2_ARRAY_CACHE") or Path.home() / ".cache" / "sp2-arrays")


def name(kind: str, owner: str, inputs: Iterable[np.ndarray]) -> str | None:
    """The set's name: kind, the owner's code, the toolchain, the inputs (None: the code's source cannot be known)."""
    code = source_key(owner)
    if code is None:
        return None
    h = hashlib.sha256(f"{kind}\0{code}\0{TOOLCHAIN}".encode())
    for a in inputs:
        a = np.ascontiguousarray(a)
        h.update(f"\0{a.dtype.str}{a.shape}".encode())
        h.update(memoryview(a).cast("B"))
    return f"{kind}-{h.hexdigest()[:32]}"


def shared(kind: str, owner: str, inputs: Iterable[np.ndarray], build: Callable[[], tuple[np.ndarray, ...]]) -> tuple[np.ndarray, ...]:
    """build()'s arrays, read-only: mapped from the cache (built there first if the set is not), in memory where the code is unknown.
    owner: the file whose import closure is the building code; inputs: every array build() reads."""
    n = name(kind, owner, inputs)
    if n is None:
        return tuple(_frozen(a) for a in build())
    out = cache_dir() / n
    try:
        return _load(out)
    except FileNotFoundError:  # (not there: built below)
        pass
    except (OSError, ValueError) as e:  # there and not loading: built again, once, saying why
        _LOG.warning("source/arrays.py: %s does not load (%s): building it again", out.name, e)
    out.parent.mkdir(parents=True, exist_ok=True)
    with open(str(out) + ".lock", "w") as lock:  # one build per set at a time, across processes
        fcntl.flock(lock, fcntl.LOCK_EX)
        try:
            return _load(out)  # (another process built it while this one waited)
        except (OSError, ValueError):
            shutil.rmtree(out, ignore_errors=True)
        _save(out, build())
    gc(GC_DAYS)
    return _load(out)  # (a fresh set that does not load raises here: no build loop)


def _frozen(a: np.ndarray) -> np.ndarray:
    a = np.ascontiguousarray(a)
    a.flags.writeable = False
    return a


def _save(out: Path, arrays: tuple[np.ndarray, ...]) -> None:
    tmp = Path(tempfile.mkdtemp(prefix=".tmp-", dir=out.parent))
    try:
        for i, a in enumerate(arrays):
            np.save(tmp / f"{i}.npy", np.ascontiguousarray(a), allow_pickle=False)
        (tmp / "count").write_text(str(len(arrays)))
        tmp.rename(out)
    except BaseException:
        shutil.rmtree(tmp, ignore_errors=True)
        raise


def _load(out: Path) -> tuple[np.ndarray, ...]:
    count = int((out / "count").read_text())
    arrays = tuple(_map(out / f"{i}.npy") for i in range(count))
    try:
        os.utime(out)  # mapped now (`gc`'s clock)
    except OSError:
        pass  # (a cache this process may not touch: it still maps)
    return arrays


def _map(f: Path) -> np.ndarray:
    a = np.load(f, mmap_mode="r", allow_pickle=False)
    return np.asarray(a) if a.size else _frozen(np.load(f, allow_pickle=False))  # (an empty file cannot be mapped)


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
    if sys.argv[1:2] == ["gc"]:
        print(f"source/arrays.py: {gc(float(sys.argv[2]) if len(sys.argv) > 2 else GC_DAYS)} sets dropped")
