"""numba's on-disk cache (cache=True) checks only the source file of the
function it compiled: a kernel that inlines another module's functions or
constants (balance/stepper.py ← balance/kernel.py ← balance/drive.py) would
go on running the old code after those change. `fresh(owner, deps)` keys
the owner module's cached kernels to every source they depend on: on any
change they are dropped (compiled anew on first use). Call it at import,
before the module's first kernel runs."""

from __future__ import annotations

import hashlib
from pathlib import Path


def fresh(owner: str, *deps: str) -> None:
    here = Path(owner)
    cache = here.parent / "__pycache__"
    key = hashlib.sha256(b"".join(Path(f).read_bytes() for f in sorted({owner, *deps}))).hexdigest()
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
