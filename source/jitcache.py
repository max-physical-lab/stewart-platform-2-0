"""numba's on-disk cache (cache=True) stamps a kernel with the source of the
file it is defined in only (numba numba's caching module, InTreeCacheLocator): a kernel
that inlines another module's functions or constants (space/nbtree.py ←
space/nbgeom.py, nbfall.py; plant/stepper.py ← kernel.py ← the drive module) went
on loading the old code after those changed (11e5002 changed only nbfall
and nbgeom: the trees and the fast wall kept the unfixed versions).

fresh(__file__), at a module's import before its kernels are decorated,
records the key of every repo source it imports, transitively
(source/closure.py), as this process runs them: the bytes each module was
compiled from (source/imported.py), not the disk now — numba inlines the
modules in memory, and a merge in the shared checkout can move the disk
under a running process (a kernel compiled from the old dependency was
stored under the new one's key, and every later checkout loaded it). A
source whose running bytes cannot be known (imported before the recording
began, and changed since the process started) keys the module's kernels to
a directory of this process alone: compiled, never shared.
ClosureLocator, first in numba's locators, puts the key into the stamp of
each kernel the module defines, and into its directory: source/jitdir.py,
one per (toolchain, module, key), shared by every checkout on this machine.
A fresh worktree loads what any other compiled from the same sources (a cold
compile was ~2 min at load 40, per worktree). Only what is recompiled
changes: results are the same bit for bit.

Kernels share the directory across processes and checkouts, so a save holds a
lock on the index (numba's own save reads the index, adds an entry, writes the
index, then the data: two processes adding different signatures at once could
leave one's index naming the other's data), and a load touches it (the gc's
clock: APFS moves atime only when it is older than mtime). Kernels take their
data as arguments: numba freezes a module global into the compiled code and
its cache does not see it change (tests/test_jitcache.py: no file I/O and no
environment read at the import of a kernel module's closure).

numba's locator list and IndexDataCacheFile are private API: tests/test_jitcache.py
pins their behavior (numba 0.68, uv.lock). The locator comes first, so
NUMBA_CACHE_DIR does not move these modules' caches; NUMBA_CACHE_LOCATOR_CLASSES
would bypass it."""

from __future__ import annotations

import fcntl
import hashlib
import os
import tempfile
from pathlib import Path

from numba.core import caching

from .closure import ROOT, imports, relative
from .imported import digest
from .jitdir import ROOT_DIR, kernels

_KEYS: dict[str, str | None] = {}  # a module's file (resolved) -> its closure's key at its import (None: unknown)
_PRIVATE: list[str] = []  # this process's own cache directory, made on first need


def key(owner) -> str | None:
    """The key of every repo source `owner` imports, transitively, as this process runs them (None:
    some source's running bytes cannot be known)."""
    h = hashlib.sha256()
    for f in sorted(imports([relative(owner)])):
        if (d := digest(ROOT / f)) is None:
            return None
        h.update(f.encode() + bytes.fromhex(d))
    return h.hexdigest()


def keyed() -> dict[str, str | None]:
    """Each module keyed so far (its resolved file) -> its closure's key at its import (None: unknown); a copy."""
    return dict(_KEYS)


def fresh(owner: str) -> None:
    """Key the module's cached kernels to its import closure (call before its first @njit)."""
    _KEYS[str(Path(owner).resolve())] = key(owner)


def _private() -> str:
    if not _PRIVATE:
        _PRIVATE.append(tempfile.mkdtemp(prefix=f"sp2-numba-{os.getpid()}-"))
    return _PRIVATE[0]


class ClosureLocator(caching.InTreeCacheLocator):
    """numba's cache for the modules that called fresh(): stamped and placed by their closure key
    (source/jitdir.py), shared by every checkout; the others: numba's own locators."""

    def __init__(self, py_func, py_file):
        super().__init__(py_func, py_file)
        k = _KEYS[str(Path(py_file).resolve())]
        self._cache_path = str(kernels(relative(py_file), k)) if k else os.path.join(_private(), relative(py_file))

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


_save, _load = caching.IndexDataCacheFile.save, caching.IndexDataCacheFile._load_index


def _locked_save(self, key, data):
    """numba's save under an exclusive lock on the index (the shared directory's other writers)."""
    with open(self._index_path + ".lock", "a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        _save(self, key, data)


def _touching_load(self):
    """numba's index load; a fresh index of the shared cache is touched (in use: source/jitdir.py gc)."""
    overloads = _load(self)
    if overloads and self._index_path.startswith(str(ROOT_DIR)):
        try:
            os.utime(self._index_path)
        except OSError:
            pass
    return overloads


if ClosureLocator not in caching.CacheImpl._locator_classes:
    caching.CacheImpl._locator_classes.insert(0, ClosureLocator)
    caching.IndexDataCacheFile.save = _locked_save
    caching.IndexDataCacheFile._load_index = _touching_load
