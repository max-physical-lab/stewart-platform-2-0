"""How many processes a parallel job runs: the cores idle now, at most a cap.

Every parallel job sizes itself here (space/pipeline.py, space/audit.py,
balance/envelope.py, balance/contacts.py, balance/montecarlo.py, and `npm test`:
pytest -n auto through tests/conftest.py, node --test-concurrency). The jobs
are CPU-bound, so processes past the idle cores only time-slice (more memory,
a numba JIT each, nothing sooner): another suite's workers beside a running
one are more slices of the same cores.

idle = cores × the idle fraction over the next WINDOW s, not the load average:
that lags a minute, so a suite starting as the one before it ends would see
that one's workers still there. The cap is SP2_WORKERS, else 2: oscar, the
laptop, runs the sessions and is CPU-bound; tools/lane.sh sets it for a heavy job
(below), on oscar and on the cloud box. The caps are ceilings, not reservations (workers()
still takes only the idle cores), and no half is set aside for the live twin:
it keeps its priority through the lanes' nice 10.
tools/lane.sh <n> sets n for a heavy job here (slots of a memory-sized pool) and SP2_LANE_GRANT: the
lane has reserved those n, so the job runs n, not the cores idle at its start (on a shared cloud box a
job started beside others took 9 of its 24 slots and held the rest idle for its whole run).

    uv run python -m space.cores    # prints the count (package.json: node --test)
"""

from __future__ import annotations

import argparse
import os

import psutil

CAP = 2  # without SP2_WORKERS: this laptop
WINDOW = 0.5  # s the idle fraction is measured over


def cap() -> int:
    v = os.environ.get("SP2_WORKERS", "")
    if not v:
        return CAP
    if not (v.isascii() and v.isdigit()) or int(v) < 1:
        raise ValueError(f"SP2_WORKERS={v!r}: want a positive integer")
    return int(v)


def count(v: str) -> int:
    """An argparse type for --workers: a positive integer (None, the default, is workers())."""
    if not (v.isascii() and v.isdigit()) or int(v) < 1:
        raise argparse.ArgumentTypeError(f"{v!r}: want a positive integer")
    return int(v)


def workers() -> int:
    n = cap()
    if n == 1 or os.environ.get("SP2_LANE_GRANT"):  # a lane's grant: its n are reserved
        return n
    idle = (os.cpu_count() or 1) * (1 - psutil.cpu_percent(WINDOW) / 100)
    return max(1, min(n, round(idle)))


def die_with_parent() -> None:
    """Call in a pool worker's initializer: the worker exits within about a second of its parent's death (a
    poll between calls: a long C call that holds the GIL, coal's, delays it). A pool's workers outlive a
    SIGKILLed or timed-out parent until their task ends (re-parented to init), and a long task spins on for
    its whole length beside the next run (19 such on oscar, 2026-10-21). The parent is the pool's own pid
    (multiprocessing.parent_process), so a parent already dead when this runs still counts."""
    import multiprocessing as mp
    import threading
    import time

    proc = mp.parent_process()
    parent = proc.pid if proc is not None and proc.pid is not None else os.getppid()

    def watch():
        while os.getppid() == parent:
            time.sleep(1.0)
        os._exit(1)

    threading.Thread(target=watch, name="die-with-parent", daemon=True).start()


if __name__ == "__main__":
    print(workers())
