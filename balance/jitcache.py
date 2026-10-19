"""`warm()`: every plant kernel compiled (or read from the cache) now, not at a
first plant step somewhere later. The cache's freshness is source/jitcache.py's;
`compiled()` says whether warm() already ran on these sources on this machine
(the cache is shared by every checkout: source/jitdir.py)."""

from __future__ import annotations

import sys


def _key() -> str:
    """Every source the plant imports, hashed (a kernel's own key covers a subset), and the Python."""
    from source.closure import fingerprint, imports  # noqa: PLC0415 — stdlib only: no numba for a check

    return f"py{sys.version_info[0]}{sys.version_info[1]}-{fingerprint(sorted(imports(['balance/plant.py'])))}"


def compiled() -> bool:
    """warm() ran on these sources: the plant's kernels are in the shared cache, a first step only loads them."""
    from source.jitdir import stamp  # noqa: PLC0415

    return stamp("plant", _key()).exists()


def warm() -> None:
    """A plant's kernels compiled into the cache: a fresh checkout's first step otherwise pays
    numba's compile (~8 s on a quiet laptop, a minute on a loaded felix) wherever it falls."""
    import numpy as np  # noqa: PLC0415 — numpy and the plant only for this

    from source.jitdir import stamp  # noqa: PLC0415

    from .plant import Plant  # noqa: PLC0415 — the plant's modules import this one
    key = _key()
    p = Plant("golf")
    p.f5(np.zeros(p.n), 3000, 0)  # a lumped command: the bank's queue
    p.step()  # balance/stepper.py steps, with the gate's update and the drives
    p.bank.step(p.t, np.zeros(p.n), np.zeros(p.n))  # the drives alone (a callback's resume)
    s = stamp("plant", key)
    s.parent.mkdir(parents=True, exist_ok=True)
    s.touch()
