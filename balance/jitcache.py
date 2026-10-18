"""numba's on-disk cache (cache=True) checks only the source file of the
function it compiled: a kernel that inlines another module's functions or
constants (balance/stepper.py ← balance/kernel.py ← balance/drive.py) would
go on running the old code after those change. `fresh(owner, deps)` keys
the owner module's cached kernels to every source they depend on: on any
change they are dropped (compiled anew on first use). Call it at import,
before the module's first kernel runs. `warm()`: every kernel compiled (or
read from the cache) now, not at a first plant step somewhere later."""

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


def warm() -> None:
    """A plant's kernels compiled into the cache: a fresh checkout's first step otherwise pays
    numba's compile (~8 s on a quiet laptop, a minute on a loaded felix) wherever it falls."""
    import numpy as np  # noqa: PLC0415 — numpy and the plant only for this

    from .plant import Plant  # noqa: PLC0415 — the plant's modules import this one
    p = Plant("golf")
    p.f5(np.zeros(p.n), 3000, 0)  # a lumped command: the bank's queue
    p.step()  # balance/stepper.py steps, with the gate's update and the drives
    p.bank.step(p.t, np.zeros(p.n), np.zeros(p.n))  # the drives alone (a callback's resume)
