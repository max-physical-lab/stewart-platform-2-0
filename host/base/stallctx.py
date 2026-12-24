"""What the machine was doing at a stall of the hub (#945). It only looks. `Snapshot`: what only another program can say (each of our threads'
scheduler state and priority, the busiest processes, the pager's counters), read by `ps` and `vm_stat` on a thread of its own, at most once per EVERY_S."""

from __future__ import annotations

import _thread
import math
import os
import subprocess
import sys
import time
from collections.abc import Callable

EVERY_S = (
    10.0  # s between snapshots: a burst of stalls is one picture, and the programs cost the machine nothing to speak of
)
ROWS = {"threads": 60, "processes": 15, "vm": 30}  # of each program's output (the busiest processes are its first)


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
