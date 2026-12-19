"""The R-hold tests' shared measuring: a recorder on the runner's lock with a tick taking it every millisecond (`measure`), its report, and the crank engine stub.
Used by tests/test_r_hold_all_writers.py and tests/test_r_hold_stop_writers.py."""

from __future__ import annotations

import math
import threading
import time

import numpy as np

from tests.calfixtures import cal_file, write_cal_file  # noqa: F401 (cal_file: the fixture the crank writers use)
from tests.test_zero_lock_hold import (
    HOLD_MAX_S,
    TICKS,
    Measured,
    Suspensions,
    emu,  # noqa: F401 (emu: the fixture)
)

CRANK_STALL_S = 0.3  # a disk stall of the store write (as the file lock's p99 under load: host/cal/calstore.py)


def measure(lock_setter, run) -> tuple[float, float, int, int, object]:
    """Run `run()` with a recorder on the runner's lock and a tick taking it every millisecond: (longest R hold, tick wait p99, ticks,
    the writer's own R takes, what run() returned). The writer's takes are the holds beyond the tick's own: a writer that never takes R
    proves nothing about R, so it fails."""
    rec = Measured(lock_setter(None))
    lock_setter(rec)
    waits: list[float] = []
    done = threading.Event()

    def tick() -> None:
        for _ in range(TICKS):
            t0 = time.perf_counter()
            with rec:
                pass
            waits.append(Suspensions.get().charged(t0, time.perf_counter()))
            time.sleep(0.001)
        done.set()

    th = threading.Thread(target=tick, daemon=True)
    th.start()
    out = None
    try:
        out = run()
    finally:
        done.wait(60)
        th.join(timeout=30)
        lock_setter(rec.inner)
    longest = max(rec.holds or [0.0])
    p99 = float(np.percentile(waits, 99)) if waits else math.inf
    return longest, p99, len(waits), len(rec.holds) - len(waits), out


def report(name: str, longest: float, p99: float, n: int, takes: int) -> None:
    print(
        f"\n{name}: longest R hold {longest * 1000:.1f} ms, tick wait p99 {p99 * 1000:.1f} ms, n={n}, writer takes of R={takes}"
    )
    assert takes >= 1, f"{name} never took R: the measure proves nothing"
    assert longest < HOLD_MAX_S, (
        f"{name} holds R for {longest * 1000:.0f} ms (the tick stalls over {HOLD_MAX_S * 1000:.0f} ms)"
    )
    assert p99 < HOLD_MAX_S, f"{name}: the tick waited {p99 * 1000:.0f} ms at p99 for R"


# ---- platform ------------------------------------------------------------------------------------------------------------------------------
