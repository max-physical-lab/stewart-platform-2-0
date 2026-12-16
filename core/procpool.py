"""The one way to make a process pool, and the rule that its workers end with their parent.

Every pool in the repo is built here: spawn context (no forked state), and each worker chains die_with_parent before the
caller's initializer. A pool's workers otherwise outlive a SIGKILLed or timed-out parent until their task ends (re-parented to
init), and a long task spins on beside the next run (19 such on oscar, 2026-10-21). core/ holds it because twin/ (below
space/) builds a pool too, and every layer above may import core/. Only this module constructs ProcessPoolExecutor
(tests/test_repo_rules.py enforces it).

A job's cores are shared by its pool's workers: tools/lane.sh and jobdesk hand the whole count to every library's thread pool
(NUMBA_NUM_THREADS and its kin), which a spawned worker inherits, so n workers ran n × n threads on n cores; each worker is told its share.
"""

from __future__ import annotations

import multiprocessing as mp
import os
import sys
import threading
import time
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from typing import Any

WATCH = 1.0  # s between a worker's checks of its parent: a poll, so a long C call holding the GIL delays the exit
THREAD_VARS = (
    "NUMBA_NUM_THREADS",
    "OMP_NUM_THREADS",
    "OPENBLAS_NUM_THREADS",
    "VECLIB_MAXIMUM_THREADS",
    "MKL_NUM_THREADS",
)  # tools/lane.sh


def granted() -> int:
    """The cores this job may run on: what tools/lane.sh or jobdesk told its thread pools (NUMBA_NUM_THREADS), else every core."""
    v = os.environ.get("NUMBA_NUM_THREADS", "")
    return int(v) if v.isascii() and v.isdigit() and int(v) >= 1 else os.cpu_count() or 1


def parent_gone(parent: int) -> bool:
    """True once the process `parent` is no longer this process's parent (it died; the child was re-parented)."""
    return os.getppid() != parent


def die_with_parent() -> None:
    """Call in a pool worker's initializer: the worker exits within about WATCH s of its parent's death.

    The parent is the pool's own pid (multiprocessing.parent_process), so a parent already dead when this runs still counts.
    """
    proc = mp.parent_process()
    parent = proc.pid if proc is not None and proc.pid is not None else os.getppid()

    def watch() -> None:
        while not parent_gone(parent):
            time.sleep(WATCH)
        os._exit(1)

    threading.Thread(target=watch, name="die-with-parent", daemon=True).start()


def _share(k: int) -> None:
    """A worker's library threads: k. A library imported later reads the variables; numba, already imported by unpickling the caller's
    initializer, rereads them (no thread of it is launched yet in a new worker)."""
    os.environ.update(dict.fromkeys(THREAD_VARS, str(k)))
    if "numba" in sys.modules:
        from numba import config

        config.reload_config()


def _chained(initializer: Callable[..., Any] | None, initargs: tuple, threads: int | None = None) -> None:
    die_with_parent()  # first: a worker whose caller initializer is slow still ends with its parent
    if threads is not None:
        _share(threads)
    if initializer is not None:
        initializer(*initargs)


def size(jobs: int) -> int:
    """The processes a pool of `jobs` independent jobs runs: SP2_WORKERS when set (a lane's grant, tools/lane.sh), else the job's cores
    (granted); never more than one per job. (space/cores.py's workers() sizes the space layer's pools by idle cores; twin/ sits below space/.)"""
    v = os.environ.get("SP2_WORKERS", "")
    if v and not (v.isascii() and v.isdigit() and int(v) >= 1):
        raise ValueError(f"SP2_WORKERS={v!r}: want a positive integer")
    return max(1, min(jobs, int(v) if v else granted()))


def pool(n: int, initializer: Callable[..., Any] | None = None, initargs: tuple = ()) -> ProcessPoolExecutor:
    """A spawn-context ProcessPoolExecutor of n workers whose workers die with this process.

    `initializer` must be a module-level function (spawn pickles it); it runs after die_with_parent, in a worker whose library
    threads are its share of the job's cores (granted() // n, at least 1).
    """
    share = max(1, granted() // max(1, n))
    return ProcessPoolExecutor(
        n, mp_context=mp.get_context("spawn"), initializer=_chained, initargs=(initializer, tuple(initargs), share)
    )
