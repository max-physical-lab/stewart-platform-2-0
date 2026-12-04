"""The hub process's run gaps (#342): a thread that wakes every PERIOD s and, when its own wake comes STALL_S or more late, reports one
`process_stall` event: how long no Python thread of this process let it run, the process's CPU seconds over that span (near the span: a thread
of ours was busy, holding the interpreter; near 0: the process was not run, the machine's other load or the OS), the 1-minute load, and each
thread's innermost frames at the moment it got back in (the holder's call is where it let go). Cheap: one sleep every PERIOD s."""

from __future__ import annotations

import os
import sys
import threading
import time
import traceback
from collections.abc import Callable

PERIOD = 0.005  # s between wakes
STALL_S = 0.04  # s late that is a stall: over half of the G474's USB_FAULT silence budget less the worst loop gap (host/link/linkio.py REAL_WRITE_TIMEOUT 0.08)
FRAMES = 4  # innermost frames kept per thread


def stacks(skip: int) -> dict:
    """{thread name: [file:line function, innermost last]} of every thread but `skip` (an ident)."""
    names = {t.ident: t.name for t in threading.enumerate()}
    return {
        names.get(ident, str(ident)): [f"{os.path.basename(f.filename)}:{f.lineno} {f.name}" for f in traceback.extract_stack(frame)[-FRAMES:]]
        for ident, frame in sys._current_frames().items()  # (the one stdlib way to read other threads' frames)
        if ident != skip
    }


class StallWatch:
    """`report(ms=, cpu_ms=, load1=, stacks=)` is called (from the watch's thread) for each stall; `start()`, `stop()`."""

    def __init__(self, report: Callable[..., object], period: float = PERIOD, stall_s: float = STALL_S):
        self.report, self.period, self.stall_s = report, period, stall_s
        self.n, self.max_ms = 0, 0.0
        self._stop = threading.Event()
        self.thread: threading.Thread | None = None

    def start(self) -> None:
        self._stop.clear()
        self.thread = threading.Thread(target=self._run, name="stall-watch", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()
        if self.thread is not None:
            self.thread.join(1.0)

    def _run(self) -> None:
        me = threading.get_ident()
        last, cpu = time.perf_counter(), time.process_time()
        while not self._stop.wait(self.period):
            now, cpu_now = time.perf_counter(), time.process_time()
            late = now - last - self.period
            if late >= self.stall_s:
                self.n, self.max_ms = self.n + 1, max(self.max_ms, late * 1e3)
                try:
                    self.report(ms=round(late * 1e3, 1), cpu_ms=round((cpu_now - cpu) * 1e3, 1), load1=round(os.getloadavg()[0], 2), stacks=stacks(me))
                except Exception:  # noqa: BLE001 a watch never takes the hub down; its counts still say what it saw
                    pass
            last, cpu = time.perf_counter(), time.process_time()
