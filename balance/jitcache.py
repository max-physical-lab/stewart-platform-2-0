"""`warm()`: every plant kernel compiled (or read from the cache) now, not at a
first plant step somewhere later. The cache's freshness is source/jitcache.py's."""

from __future__ import annotations


def warm() -> None:
    """A plant's kernels compiled into the cache: a fresh checkout's first step otherwise pays
    numba's compile (~8 s on a quiet laptop, a minute on a loaded felix) wherever it falls."""
    import numpy as np  # noqa: PLC0415 — numpy and the plant only for this

    from .plant import Plant  # noqa: PLC0415 — the plant's modules import this one
    p = Plant("golf")
    p.f5(np.zeros(p.n), 3000, 0)  # a lumped command: the bank's queue
    p.step()  # balance/stepper.py steps, with the gate's update and the drives
    p.bank.step(p.t, np.zeros(p.n), np.zeros(p.n))  # the drives alone (a callback's resume)
