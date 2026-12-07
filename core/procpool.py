"""The one way to make a process pool, and the rule that its workers end with their parent.

Every pool in the repo is built here: spawn context (no forked state), and each worker chains die_with_parent before the
caller's initializer. A pool's workers otherwise outlive a SIGKILLed or timed-out parent until their task ends (re-parented to
init), and a long task spins on beside the next run (19 such on oscar, 2026-10-21). core/ holds it because twin/ (below
space/) builds a pool too, and every layer above may import core/. Only this module constructs ProcessPoolExecutor
(tests/test_repo_rules.py enforces it).
"""

from __future__ import annotations

import multiprocessing as mp
import os
import threading
import time
from collections.abc import Callable
from concurrent.futures import ProcessPoolExecutor
from typing import Any

WATCH = 1.0  # s between a worker's checks of its parent: a poll, so a long C call holding the GIL delays the exit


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


def _chained(initializer: Callable[..., Any] | None, initargs: tuple) -> None:
    die_with_parent()  # first: a worker whose caller initializer is slow still ends with its parent
    if initializer is not None:
        initializer(*initargs)


def size(jobs: int) -> int:
    """The processes a pool of `jobs` independent jobs runs: SP2_WORKERS when set (a lane's grant, tools/lane.sh), else every core;
    never more than one per job. (space/cores.py's workers() sizes the space layer's pools by idle cores; twin/ sits below space/.)"""
    v = os.environ.get("SP2_WORKERS", "")
    if v and not (v.isascii() and v.isdigit() and int(v) >= 1):
        raise ValueError(f"SP2_WORKERS={v!r}: want a positive integer")
    return max(1, min(jobs, int(v) if v else (os.cpu_count() or 1)))


def pool(n: int, initializer: Callable[..., Any] | None = None, initargs: tuple = ()) -> ProcessPoolExecutor:
    """A spawn-context ProcessPoolExecutor of n workers whose workers die with this process.

    `initializer` must be a module-level function (spawn pickles it); it runs after die_with_parent.
    """
    return ProcessPoolExecutor(n, mp_context=mp.get_context("spawn"), initializer=_chained, initargs=(initializer, tuple(initargs)))
