"""What the machine was doing at a stall of the hub (#945), recorded by host/base/stallwatch.py. It only looks.

`Usage`: this process's page faults and context switches over a span (getrusage, microseconds, every wake of the watch): `majflt` sets a stall of
page-ins apart. `csw` is every switch, slept or preempted: macOS counts both as nivcsw (measured 12-14: 1000 sleeps gave nvcsw 0, nivcsw 1031).
`core_wait_ms` (macOS) is the time our threads stood ready to run with no core for them, summed over the threads: a stall with it near
zero and little CPU was blocked (a lock, the kernel), not crowded out. `thermal` (macOS) is the SoC's thermal pressure level as the OS posts it
(0 nominal, 1 moderate, 2 heavy ...) when the stall was reported: the fanless Macs cut cores and clocks at 2, and the stalls of seconds began and
ended there (felix 12-15: 38 stalls of 250 ms and more per hour at 2, 15 at 1, 0.5 at 0; the cause of the cut itself is not measured).
`Snapshot`: what only another program can say (each of our threads' scheduler state and priority, the busiest processes, the pager's counters),
read by `ps` and `vm_stat` on a thread of its own, at most once per EVERY_S."""

from __future__ import annotations

import _thread
import collections
import ctypes
import math
import os
import resource
import subprocess
import sys
import time
from collections.abc import Callable

EVERY_S = (
    10.0  # s between snapshots: a burst of stalls is one picture, and the programs cost the machine nothing to speak of
)
KEEP = 4096  # usage readings kept (the watch wakes every 5 ms: 20 s)
ROWS = {"threads": 60, "processes": 15, "vm": 30}  # of each program's output (the busiest processes are its first)


def core_wait() -> Callable[[], float]:
    """Seconds this process's threads have waited for a core, since it started. 0 where the kernel does not say. macOS: proc_pid_rusage's
    rusage_info_v4 (a struct of the macOS SDK), mach time units; ri_runnable_time counts running too (12-14: a spinner beside 16 busy loops, 1.00 s
    runnable, 0.40 s CPU; alone 1.00 and 1.00), so the wait is that less ri_user_time and ri_system_time."""
    if sys.platform != "darwin":
        return lambda: 0.0
    lib = ctypes.CDLL(None)
    base = (ctypes.c_uint32 * 2)()
    lib.mach_timebase_info(base)
    info, pid = (ctypes.c_uint64 * 37)(), os.getpid()  # uuid (2 words) and 35 counters
    return lambda: (
        0.0 if lib.proc_pid_rusage(pid, 4, info) else (info[36] - info[2] - info[3]) * base[0] / base[1] / 1e9
    )


def thermal() -> Callable[[], int | None]:
    """The thermal pressure level (notifyd's `com.apple.system.thermalpressurelevel` state, a read of about 10 us), None where there is none."""
    if sys.platform != "darwin":
        return lambda: None
    lib = ctypes.CDLL(None)
    token, state = ctypes.c_int(), ctypes.c_uint64()
    if lib.notify_register_check(b"com.apple.system.thermalpressurelevel", ctypes.byref(token)):
        return lambda: None
    return lambda: None if lib.notify_get_state(token, ctypes.byref(state)) else int(state.value)


class Usage:
    """The process's counters as the watch read them, and their growth since a time."""

    def __init__(self) -> None:
        self.seen: collections.deque[tuple[float, int, int, float]] = collections.deque(maxlen=KEEP)
        self._core_wait = core_wait()
        self._thermal = thermal()

    def note(self, now: float) -> None:
        r = resource.getrusage(resource.RUSAGE_SELF)
        self.seen.append((now, r.ru_majflt, r.ru_nvcsw + r.ru_nivcsw, self._core_wait()))

    def since(self, t: float) -> dict[str, float]:
        """The counts' growth from the last reading at or before `t` (the oldest kept, when `t` is older) to the last one; {} before any."""
        if not self.seen:
            return {}
        base = next((row for row in reversed(self.seen) if row[0] <= t), self.seen[0])
        end = self.seen[-1]
        level = self._thermal()
        return {
            "majflt": end[1] - base[1],
            "csw": end[2] - base[2],
            "core_wait_ms": round((end[3] - base[3]) * 1e3, 1),
            **({} if level is None else {"thermal": level}),
        }


def _programs() -> dict[str, list[str]]:
    pid = str(os.getpid())
    if sys.platform == "darwin":
        return {
            "threads": ["/bin/ps", "-M", "-p", pid],
            "processes": ["/bin/ps", "-Aro", "pid,pri,state,%cpu,time,comm"],
            "vm": ["/usr/bin/vm_stat"],
        }
    return {
        "threads": ["/bin/ps", "-L", "-o", "tid,pri,state,pcpu,time,comm", "-p", pid],
        "processes": ["/bin/ps", "-eo", "pid,pri,state,pcpu,time,comm", "--sort=-pcpu"],
        "vm": ["/bin/cat", "/proc/vmstat"],
    }


def start_picture(run: Callable[[str], None], why: str) -> None:
    """Runs `run(why)` on a thread of its own and returns at once. Not Thread.start: that waits for the new thread to run, and the caller is the watch, mid-stall."""
    _thread.start_new_thread(run, (why,))


class Snapshot:
    """`take(why)` returns at once; `report(context=why, threads=, processes=, vm=)` follows from a thread of its own."""

    def __init__(self, report: Callable[..., object]):
        self.report = report
        self._at = -math.inf  # monotonic s of the last one

    def take(self, why: str) -> bool:
        """True when a picture is asked for; False where one was taken less than EVERY_S ago, and this one is not taken."""
        now = time.monotonic()
        if now - self._at < EVERY_S:
            return False
        self._at = now
        start_picture(self._run, why)
        return True

    def _run(self, why: str) -> None:
        out = {}
        for name, program in _programs().items():
            try:  # (close_fds=False with a full path: posix_spawn, not a fork of the hub's memory; our descriptors are not inherited anyway)
                done = subprocess.run(program, capture_output=True, text=True, timeout=5, close_fds=False)
                out[name] = (done.stdout or done.stderr).splitlines()[: ROWS[name]]
            except (OSError, subprocess.SubprocessError) as e:
                out[name] = [f"{type(e).__name__}: {e}"]
        self.report(context=why, **out)
