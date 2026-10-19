"""The space kernels' numba decorator (cached) and their cache's freshness."""

from __future__ import annotations

import hashlib
from pathlib import Path

from numba import njit as _njit


def fresh(here: Path) -> None:
    """numba's on-disk cache checks only the source file of the function it
    compiled: a kernel inlining another module's (nbtree, nbprobe → nbgeom →
    nbfall's rest) would go on running the old code after that one changes
    (balance/jitcache.py). Every kernel cache in `here` is keyed to every
    source there that compiles one: on any change all are dropped (compiled
    anew on first use). Run at this module's import, before any kernel loads:
    their modules all import njit (through space/ik.py) first."""
    src = sorted(f for f in here.glob("*.py") if b"njit" in f.read_bytes())
    key = hashlib.sha256(b"".join(f.name.encode() + f.read_bytes() for f in src)).hexdigest()
    cache = here / "__pycache__"
    stamp = cache / "kernels.nbdeps"
    try:
        if stamp.read_text() == key:
            return
    except OSError:
        pass
    for f in src:
        for c in cache.glob(f"{f.stem}.*.nb[ic]"):
            c.unlink(missing_ok=True)  # another process may be at it too: a recompile at worst
    cache.mkdir(exist_ok=True)
    stamp.write_text(key)


fresh(Path(__file__).parent)


def njit(**kw):
    """Compiled once, cached; float division as numpy (inf/nan, as JS), not raising; without
    the GIL (only these kernels: coal's queries hold it, so parallel walks take processes)."""
    return _njit(cache=True, error_model="numpy", nogil=True, **kw)
