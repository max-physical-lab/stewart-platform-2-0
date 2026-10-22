"""A process pool whose workers each run one thread: processes × threads ≤ the cores.

numpy's BLAS, OpenMP, Accelerate and numba each start a thread pool per process at import, so N workers on N cores
oversubscribe ~15× (rl.bank -j 10: load 135, each worker at ~50 % of a core). The limits are environment variables
read when those libraries load, and a spawned worker imports them before any initializer runs, so they go into the
environment the workers inherit, for the pool's life (the parent's own pools, already loaded, are untouched).
Each worker also dies with its parent (space/cores.py die_with_parent): a killed run leaves no pool spinning.
"""

from __future__ import annotations

import os
from collections.abc import Iterator
from concurrent.futures import ProcessPoolExecutor
from contextlib import contextmanager

from space.cores import die_with_parent

ONE = {k: "1" for k in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "VECLIB_MAXIMUM_THREADS", "MKL_NUM_THREADS",
                        "NUMBA_NUM_THREADS")}


def _start(initializer, initargs) -> None:
    die_with_parent()  # a killed or timed-out parent takes its workers with it (space/cores.py)
    if initializer is not None:
        initializer(*initargs)


@contextmanager
def pool(jobs: int, initializer=None, initargs=()) -> Iterator[ProcessPoolExecutor]:
    saved = {k: os.environ.get(k) for k in ONE}
    os.environ.update(ONE)
    try:
        with ProcessPoolExecutor(jobs, initializer=_start, initargs=(initializer, initargs)) as ex:
            yield ex
    finally:
        for k, v in saved.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
