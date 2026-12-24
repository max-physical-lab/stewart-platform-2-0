"""What the machine gave this process's threads, by the kernel's own counters, the machine's heat, and the cores macOS uses. macOS only (all answer None elsewhere).

Three things make the same work take longer, and each shows in its own number: threads that stand ready with no core for them (`wait`), macOS running
them on the efficiency cores (`fast` well under `busy`), and cores the heat has clocked down (`fast_cycles` per `fast`: 3.5 GHz
on a cool felix, 1.36 after a minute at heat level 2, 12-25). `instructions` says whether it was the same work (#1971)."""

from __future__ import annotations

import ctypes
import os
import sys
from collections.abc import Callable
from typing import NamedTuple

FLAVOR, WORDS = 6, 58  # proc_pid_rusage's rusage_info_v6 (the macOS SDK's resource header), as 64-bit words
USER, SYSTEM, INSTRUCTIONS, CYCLES = 2, 3, 31, 32  # the words read
RUNNABLE, USER_FAST, SYSTEM_FAST, FAST_CYCLES = 36, 38, 39, 41


class Cpu(NamedTuple):
    """Totals over all the process's threads, since it started."""

    busy: float  # s on a core
    fast: float  # s of those on a fast core
    wait: float  # s ready to run, with no core
    cycles: float
    fast_cycles: float  # of those, on a fast core
    instructions: float


def counters() -> Callable[[], Cpu | None]:
    """The reader of this process's totals (a call of some microseconds). None where the kernel does not say."""
    if sys.platform != "darwin":
        return lambda: None
    lib = ctypes.CDLL(None)
    base = (ctypes.c_uint32 * 2)()
    lib.mach_timebase_info(base)
    tick = base[0] / base[1] / 1e9  # s of one unit of the kernel's times
    w, pid = (ctypes.c_uint64 * WORDS)(), os.getpid()

    def read() -> Cpu | None:
        if lib.proc_pid_rusage(pid, FLAVOR, w):
            return None
        busy = w[USER] + w[SYSTEM]
        # The kernel's runnable time counts running too (12-14: a spinner beside 16 busy loops, 1.00 s runnable, 0.40 s CPU; alone 1.00 and 1.00).
        return Cpu(
            busy * tick,
            (w[USER_FAST] + w[SYSTEM_FAST]) * tick,
            (w[RUNNABLE] - busy) * tick,
            w[CYCLES],
            w[FAST_CYCLES],
            w[INSTRUCTIONS],
        )

    return read


def thermal() -> Callable[[], int | None]:
    """The reader of the SoC's thermal pressure level (notifyd's `com.apple.system.thermalpressurelevel` state, about 10 us): 0 nominal, 1 moderate,
    2 heavy. The fanless Macs clock their cores down at 2 (felix 12-15: 38 stalls of 250 ms and more per hour at 2, 15 at 1, 0.5 at 0)."""
    if sys.platform != "darwin":
        return lambda: None
    lib = ctypes.CDLL(None)
    token, state = ctypes.c_int(), ctypes.c_uint64()
    if lib.notify_register_check(b"com.apple.system.thermalpressurelevel", ctypes.byref(token)):
        return lambda: None
    return lambda: None if lib.notify_get_state(token, ctypes.byref(state)) else int(state.value)


def allowed() -> Callable[[], int | None]:
    """The reader of how many cores macOS lets its scheduler use now (the mask `kern.sched_recommended_cores`). Fewer than the machine has: it holds
    some back, and threads wait beside idle cores."""
    if sys.platform != "darwin":
        return lambda: None
    lib = ctypes.CDLL(None)
    mask, size = ctypes.c_uint64(), ctypes.c_size_t(8)
    ask = (b"kern.sched_recommended_cores", ctypes.byref(mask), ctypes.byref(size), None, ctypes.c_size_t(0))
    return lambda: None if lib.sysctlbyname(*ask) else mask.value.bit_count()
