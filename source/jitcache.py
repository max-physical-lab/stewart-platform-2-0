"""numba's on-disk cache (cache=True) checks only the source file of the
function it compiled (numba caching.py: the owner's stamp): a kernel that
inlines another module's functions or constants (space/nbtree.py ←
space/nbgeom.py, nbfall.py; balance/stepper.py ← kernel.py ← drive.py) goes
on running the old code after those change (11e5002 changed only nbfall
and nbgeom: the trees and the fast wall kept the unfixed versions).
fresh(__file__) keys the owner module's cached kernels to every repo source
it imports, transitively (source/closure.py): on any change they are
dropped and compiled anew on first use. Call it at import, before the
module's first kernel runs; it decides only whether to recompile, so
results are the same bit for bit."""

from __future__ import annotations

import hashlib
from pathlib import Path

from .closure import ROOT, imports, relative


def fresh(owner: str) -> None:
    here = Path(owner)
    cache = here.parent / "__pycache__"
    files = sorted(imports([relative(here)]))
    h = hashlib.sha256()
    for f in files:
        h.update(f.encode())
        h.update((ROOT / f).read_bytes())
    key = h.hexdigest()
    stamp = cache / f"{here.stem}.nbdeps"
    try:
        if stamp.read_text() == key:
            return
    except OSError:
        pass
    for f in cache.glob(f"{here.stem}.*.nb[ic]"):
        f.unlink(missing_ok=True)  # another process may be at it too: a recompile at worst
    cache.mkdir(exist_ok=True)
    stamp.write_text(key)
