"""numba's on-disk cache (cache=True) stamps a kernel with the source of the
file it is defined in only (numba caching.py, InTreeCacheLocator): a kernel
that inlines another module's functions or constants (space/nbtree.py ←
space/nbgeom.py, nbfall.py; balance/stepper.py ← kernel.py ← drive.py) went
on loading the old code after those changed (11e5002 changed only nbfall
and nbgeom: the trees and the fast wall kept the unfixed versions).

fresh(__file__), at a module's import before its kernels are decorated,
records the key of every repo source it imports, transitively, as read now
(source/closure.py); ClosureLocator, first in numba's locators, puts that key
into the stamp of each kernel the module defines. numba drops an index whose
stamp is not the caller's, so a process still running old code stores its
kernels under its old key and a fresh one never loads them (no files deleted
here: numba's own index swap). Only what is recompiled changes: results are
the same bit for bit. numba's locator list is private API: tests/test_jitcache.py
pins its behavior (numba 0.68, uv.lock). It comes first, so NUMBA_CACHE_DIR does not
move these modules' caches; NUMBA_CACHE_LOCATOR_CLASSES would bypass it."""

from __future__ import annotations

import hashlib
from functools import cache
from pathlib import Path

from numba.core import caching

from .closure import ROOT, imports, relative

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
    """numba's in-tree cache, its source stamp also the module's closure key; only
    for modules that called fresh() (the others: numba's own locators)."""

    @classmethod
    def from_function(cls, py_func, py_file):
        if str(Path(py_file).resolve()) not in _KEYS:
            return None
        self = super().from_function(py_func, py_file)
        if self is None:  # numba's other locators stamp the file alone: the stale kernels again, silently
            raise RuntimeError(f"{py_file}: its __pycache__ is not writable, and its kernels' cache must be keyed "
                               "to their imports (source/jitcache.py)")
        return self

    def get_source_stamp(self):
        return super().get_source_stamp(), _KEYS[str(Path(self._py_file).resolve())]


if ClosureLocator not in caching.CacheImpl._locator_classes:
    caching.CacheImpl._locator_classes.insert(0, ClosureLocator)
