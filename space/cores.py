"""How many processes a parallel job runs: the cores idle now, at most a cap.

Every parallel job sizes itself here (space/pipeline.py, space/audit.py,
balance/envelope.py, balance/contacts.py, balance/montecarlo.py, and `npm test`:
pytest -n auto through tests/conftest.py, node --test-concurrency). The jobs
are CPU-bound, so processes past the idle cores only time-slice (more memory,
a numba JIT each, nothing sooner): with seven sessions' suites side by side on
felix (load 160), another suite's eight workers are eight more slices of the
same eight cores.

idle = cores × the idle fraction over the next WINDOW s, not the load average:
that lags a minute, so a suite starting as the one before it ends (tools/
felix-test.sh queues them) would see that one's eight workers still there.
The cap is SP2_WORKERS, else 2: oscar, the laptop, runs the sessions and is
CPU-bound. felix's scripts split its cores into lanes: tools/felix-test.sh sets
it to ncpu/2 (the suite), tools/felix-slot.sh (tools/felix-run.sh) to ncpu/4
per run slot, two slots: together they fill the machine. The caps are ceilings,
not reservations (workers() still takes only the idle cores), and no half is set
aside for the live twin: it keeps its priority through the lanes' nice 10.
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


if __name__ == "__main__":
    print(workers())
