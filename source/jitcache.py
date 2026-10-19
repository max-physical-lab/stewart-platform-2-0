"""numba's on-disk cache (cache=True) stamps a kernel with the source of the
file it is defined in only (numba caching.py, InTreeCacheLocator): a kernel
that inlines another module's functions or constants (space/nbtree.py ←
space/nbgeom.py, nbfall.py; balance/stepper.py ← kernel.py ← drive.py) went
on loading the old code after those changed (11e5002 changed only nbfall
and nbgeom: the trees and the fast wall kept the unfixed versions).

fresh(__file__), at a module's import before its kernels are decorated,
records the key of every repo source it imports, transitively, as read now
(source/closure.py); ClosureLocator, first in numba's locators, puts that key
into the stamp of each kernel the module defines, and into its directory:
source/jitdir.py, one per (module, key), shared by every checkout on this
machine. A fresh worktree loads what any other compiled from the same sources
(a cold compile was ~2 min at load 40, per worktree), and a process still
running old code stores its kernels under its old key, where a fresh one never
looks. Only what is recompiled changes: results are the same bit for bit.

Kernels share the directory across processes and checkouts, so a save holds a
lock on the index (numba's own save reads the index, adds an entry, writes the
index, then the data: two processes adding different signatures at once could
leave one's index naming the other's data). Kernels take their data as
arguments: numba freezes a module global into the compiled code and its cache
does not see it change (none of the kernel modules reads an asset at import).

numba's locator list and IndexDataCacheFile are private API: tests/test_jitcache.py
pins their behavior (numba 0.68, uv.lock). The locator comes first, so
NUMBA_CACHE_DIR does not move these modules' caches; NUMBA_CACHE_LOCATOR_CLASSES
would bypass it."""

from __future__ import annotations

import fcntl
import hashlib
from functools import cache
from pathlib import Path

from numba.core import caching

from .closure import ROOT, imports, relative
from .jitdir import kernels

_KEYS: dict[str, str] = {}  # a module's file (resolved) -> its closure's key at its import


@cache
def _digest(root: Path, f: str, stamp: tuple) -> bytes:
    """A repo file's name and contents, hashed (memoized while its mtime and size stay)."""
    return hashlib.sha256(f.encode() + (root / f).read_bytes()).digest()


def key(owner) -> str:
    """The key of every repo source `owner` imports, transitively, as they are on disk now."""
    h = hashlib.sha256()
    for f in sorted(imports([relative(owner)])):
        st = (ROOT / f).stat()
        h.update(_digest(ROOT, f, (st.st_mtime_ns, st.st_size)))
    return h.hexdigest()


def fresh(owner: str) -> None:
    """Key the module's cached kernels to its import closure (call before its first @njit)."""
    _KEYS[str(Path(owner).resolve())] = key(owner)


class ClosureLocator(caching.InTreeCacheLocator):
    """numba's cache for the modules that called fresh(): stamped and placed by their closure key
    (source/jitdir.py), shared by every checkout; the others: numba's own locators."""

    def __init__(self, py_func, py_file):
        super().__init__(py_func, py_file)
        self._cache_path = str(kernels(relative(py_file), _KEYS[str(Path(py_file).resolve())]))

    @classmethod
    def from_function(cls, py_func, py_file):
        if str(Path(py_file).resolve()) not in _KEYS:
            return None
        self = super().from_function(py_func, py_file)
        if self is None:  # numba's other locators stamp the file alone: the stale kernels again, silently
            raise RuntimeError(f"{py_file}: its kernels' cache directory is not writable "
                               f"({kernels(relative(py_file), 'key')}, source/jitdir.py), and their cache "
                               "must be keyed to their imports (source/jitcache.py)")
        return self

    def get_source_stamp(self):
        return super().get_source_stamp(), _KEYS[str(Path(self._py_file).resolve())]


_save = caching.IndexDataCacheFile.save


def _locked_save(self, key, data):
    """numba's save under an exclusive lock on the index (the shared directory's other writers)."""
    with open(self._index_path + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _save(self, key, data)


if ClosureLocator not in caching.CacheImpl._locator_classes:
    caching.CacheImpl._locator_classes.insert(0, ClosureLocator)
    caching.IndexDataCacheFile.save = _locked_save
