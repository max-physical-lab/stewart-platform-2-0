"""What the machine was doing at a stall of the hub (#945), recorded by host/base/stallwatch.py. It only looks.

`Usage`: this process's page faults and context switches over a span (getrusage, microseconds, every wake of the watch): `majflt` sets a stall of
page-ins apart. `csw` is every switch, slept or preempted: macOS counts both as nivcsw (measured 12-14: 1000 sleeps gave nvcsw 0, nivcsw 1031).
`Snapshot`: what only another program can say (each of our threads' scheduler state and priority, the busiest processes, the pager's counters),
read by `ps` and `vm_stat` on a thread of its own, at most once per EVERY_S."""

from __future__ import annotations

import _thread
import collections
import math
import os
import resource
import subprocess
import sys
import time
from collections.abc import Callable

EVERY_S = 10.0  # s between snapshots: a burst of stalls is one picture, and the programs cost the machine nothing to speak of
KEEP = 4096  # usage readings kept (the watch wakes every 5 ms: 20 s)
ROWS = {"threads": 60, "processes": 15, "vm": 30}  # of each program's output (the busiest processes are its first)


class Usage:
    """The process's counters as the watch read them, and their growth since a time."""

    def __init__(self) -> None:
        self.seen: collections.deque[tuple[float, int, int]] = collections.deque(maxlen=KEEP)

    def note(self, now: float) -> None:
        r = resource.getrusage(resource.RUSAGE_SELF)
        self.seen.append((now, r.ru_majflt, r.ru_nvcsw + r.ru_nivcsw))

    def since(self, t: float) -> dict[str, int]:
        """The counts' growth from the last reading at or before `t` (the oldest kept, when `t` is older) to the last one; {} before any."""
        if not self.seen:
            return {}
        base = next((row for row in reversed(self.seen) if row[0] <= t), self.seen[0])
        end = self.seen[-1]
        return {"majflt": end[1] - base[1], "csw": end[2] - base[2]}


def _programs() -> dict[str, list[str]]:
    pid = str(os.getpid())
    if sys.platform == "darwin":
        return {"threads": ["/bin/ps", "-M", "-p", pid], "processes": ["/bin/ps", "-Aro", "pid,pri,state,%cpu,time,comm"], "vm": ["/usr/bin/vm_stat"]}
    return {
        "threads": ["/bin/ps", "-L", "-o", "tid,pri,state,pcpu,time,comm", "-p", pid],
        "processes": ["/bin/ps", "-eo", "pid,pri,state,pcpu,time,comm", "--sort=-pcpu"],
        "vm": ["/bin/cat", "/proc/vmstat"],
    }


class Snapshot:
    """`take(why)` returns at once; `report(context=why, threads=, processes=, vm=)` follows from a thread of its own."""

    def __init__(self, report: Callable[..., object]):
        self.report = report
        self._at = -math.inf  # monotonic s of the last one

    def take(self, why: str) -> None:
        now = time.monotonic()
        if now - self._at < EVERY_S:
            return
        self._at = now
        _thread.start_new_thread(self._run, (why,))  # (not Thread.start: it waits for the new thread to run, and the caller is the watch, mid-stall)

    def _run(self, why: str) -> None:
        out = {}
        for name, program in _programs().items():
            try:  # (close_fds=False with a full path: posix_spawn, not a fork of the hub's memory; our descriptors are not inherited anyway)
                done = subprocess.run(program, capture_output=True, text=True, timeout=5, close_fds=False)
                out[name] = (done.stdout or done.stderr).splitlines()[: ROWS[name]]
            except (OSError, subprocess.SubprocessError) as e:
                out[name] = [f"{type(e).__name__}: {e}"]
        self.report(context=why, **out)
