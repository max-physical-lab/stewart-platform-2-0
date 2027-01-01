"""The hub event loop's run gaps (#807): `LoopWatch.run()` is a task of the loop it watches, beating every `beat`; a thread that finds
the beat `stall_s` late takes the loop thread's frames while it is still held there, and `report(ms=, stack=, load1=)` is called on the
loop once it is back. A blocking call that let the interpreter go (a lock, a file, a socket) answers no HTTP request meanwhile, and no
thread stall says so: this is the watch for that case (host/tools/deployinfo.py starts it).

Not here: the hub process's own run gaps and its threads' silences. `StallWatch` watched those for the Python runner, which #1303
deleted along with the watch's only instantiation; the class is retired (#1729, guarded by tests/test_stallwatch.py). The daemon watches
its own process gaps and the link reader's and TARGET stream's silences (rtcore/crates/sp2-daemon/src/link_watch.rs), which
host/rtclient/machine.py logs as `process_stall`/`thread_stall`/`thread_hold` and asks host/base/stallctx.py `Snapshot` for the machine's
picture; the drive gate reads a stall from the daemon's jitter (host/served/rtrun.py `RtRunner.stalls`, host/cal/zerogate.py). The hub
process's own gaps on the RT path are not observed (host/rtclient/eventrows.py `_on_run_gap` says so); `LoopWatch` covers the event loop."""

from __future__ import annotations

import asyncio
import os
import sys
import threading
import time
from collections.abc import Callable

LOOP_BEAT = 0.1  # s between the event loop's beats
LOOP_STALL_S = 0.5  # s late: half of the 1 s a reader of /api/deploy allowed (set for lanewatch, retired 2026-12-14)
FRAMES = 4  # innermost frames kept per thread


def _innermost(f) -> list[str]:
    """[file:line function, innermost last] of a thread's frame: its FRAMES innermost."""
    rows: list[str] = []
    while (
        f is not None and len(rows) < FRAMES
    ):  # (the frames' own fields: no source lines read, which traceback's extract does through linecache)
        rows.append(f"{os.path.basename(f.f_code.co_filename)}:{f.f_lineno} {f.f_code.co_name}")
        f = f.f_back
    return rows[::-1]


class LoopWatch:
    """`run()` is a task of the loop it watches, beating every `beat`; a thread that finds the beat `stall_s` late takes the loop thread's frames
    while it is still held there; `report(ms=, stack=, load1=)` is called on the loop once it is back."""

    def __init__(self, report: Callable[..., object], beat: float = LOOP_BEAT, stall_s: float = LOOP_STALL_S):
        self.report, self.beat, self.stall_s = report, beat, stall_s
        self._at = 0.0  # perf_counter of the last beat
        self._held: list[str] | None = None  # the loop thread's frames during the stall under way

    async def run(self) -> None:
        stop = threading.Event()
        self._at, self._held = time.perf_counter(), None
        threading.Thread(target=self._watch, args=(threading.get_ident(), stop), name="loop-watch", daemon=True).start()
        try:
            while True:
                await asyncio.sleep(self.beat)
                now = time.perf_counter()
                late, self._at = now - self._at - self.beat, now
                held, self._held = self._held, None
                if late >= self.stall_s:
                    self.report(ms=round(late * 1e3, 1), stack=held, load1=round(os.getloadavg()[0], 2))
        finally:
            stop.set()

    def _watch(self, loop_thread: int, stop: threading.Event) -> None:
        while not stop.wait(self.beat):
            if self._held is None and time.perf_counter() - self._at - self.beat >= self.stall_s:
                self._held = _innermost(sys._current_frames().get(loop_thread))
