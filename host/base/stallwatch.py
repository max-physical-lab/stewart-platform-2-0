"""The hub process's run gaps (#342): a thread that wakes every PERIOD s and, when its own wake comes STALL_S or more late, reports one
`process_stall` event: how long no Python thread of this process let it run, the process's CPU seconds over that span (near the span: a thread
of ours was busy, holding the interpreter; near 0: the process was not run, the machine's other load or the OS), the 1-minute load, and each
thread's innermost frames at the moment it got back in (the holder's call is where it let go). Cheap: one sleep every PERIOD s.

There is no dump during a stall: faulthandler's timer (dump_traceback_later) walks the running threads' frames without the interpreter,
and on 12-05 its C thread spun in that walk (_PyFrame_SafeGetCode, its dump cut off mid-line) while every Python thread waited: the REAL
hub stopped answering and took SIGKILL to stop (#372). The stacks taken when the watch gets back in (under the interpreter) are the record.

Each stall also carries `gc_ms`, `gc_gens`: the cyclic collector's time inside its span, and the generations it ran (gc.callbacks times every
collection: the dumps show a different thread each time, which a collection run by whichever thread allocated would; #344). And `majflt`, `vcsw`,
`ivcsw` over it (host/base/stallctx.py Usage).

A `thread_stall` is a watched beat gone quiet while the watch itself runs: a thread's turn, or the last TARGET written with the drives on
(the link's beats: what the G474 holds on and, long enough, lets go on, whichever thread is to blame, #945). Its `ms` runs to the latest beat the watch has seen:
`blind_ms` is how long the watch had not looked before that, so the silence itself was at least `ms - blind_ms`. A silence still open after OPEN_S
is reported as `open` (a beat may never come again), and again when it ends. `snapshot(why)`, where given, is asked for the
machine's picture while such a silence lasts, and after a process stall of SNAPSHOT_S.

`LoopWatch` is the same for the hub's event loop (#807), which can be held while every thread runs: a blocking call that let the interpreter go
(a lock, a file, a socket) answers no HTTP request and no stall above says so."""

from __future__ import annotations

import asyncio
import collections
import gc
import os
import sys
import threading
import time
from collections.abc import Callable

from host.base.stallctx import Usage


PERIOD = 0.005  # s between wakes
STALL_S = 0.04  # s late that is a stall: over half of the G474's USB_QUIET silence budget less the worst loop gap (the daemon's LINK_STALL_S, 40 ms: rtcore serial_io.rs; under its LINK_TIMEOUT_S 50 ms, so a stall is reported before it costs the link; the G474 holds at USB_QUIET 250 ms)
THREAD_STALL_S = 0.1  # s without a beat before a watched thread's stacks are taken: the link reader's pump waits at most a quarter of LINK_TIMEOUT (12.5 ms)
# and the G474 holds (host_quiet) after 250 ms of host silence
OPEN_S = 1.0  # s a thread's silence lasts before it is reported while still open
SNAPSHOT_S = 0.15  # s a process stall asks for the machine's picture: over half that budget
FRAMES = 4  # innermost frames kept per thread
LOOP_BEAT = 0.1  # s between the event loop's beats
LOOP_STALL_S = 0.5  # s late: half of the 1 s a reader of /api/deploy allowed (set for lanewatch, retired 2026-12-14)
FEEDS = (
    "process",
    "real-link",
    "target",
)  # whose stall starves the G474 or its reader: the whole process, the link reader, the TARGET stream
KEPT = 256  # stalls of THREAD_STALL_S or more remembered for `over`


def stacks(skip: int) -> dict:
    """{thread name: [file:line function, innermost last]} of every thread but `skip` (an ident)."""
    names = {t.ident: t.name for t in threading.enumerate()}
    out = {}
    for ident, frame in sys._current_frames().items():  # (the one stdlib way to read other threads' frames)
        if ident == skip:
            continue
        out[names.get(ident, str(ident))] = _innermost(frame)
    return out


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


class GcTimes:
    """Every cyclic collection's (start, end, generation) on time.perf_counter, the last KEEP; `install()`, `remove()`."""

    KEEP = 512

    def __init__(self) -> None:
        self.done: collections.deque = collections.deque(maxlen=self.KEEP)
        self._t0: float | None = None  # a collection's start while it runs
        self._gen = None
        self.n, self.max_ms = 0, 0.0

    def __call__(self, phase: str, info: dict) -> None:
        if phase == "start":
            self._gen, self._t0 = info.get("generation"), time.perf_counter()
        elif self._t0 is not None:
            t1 = time.perf_counter()
            self.done.append((self._t0, t1, self._gen))
            self.n, self.max_ms, self._t0 = self.n + 1, max(self.max_ms, (t1 - self._t0) * 1e3), None

    def install(self) -> None:
        if self not in gc.callbacks:
            gc.callbacks.append(self)

    def remove(self) -> None:
        if self in gc.callbacks:
            gc.callbacks.remove(self)

    def within(self, a: float, b: float) -> tuple[float, list]:
        """(ms of collection inside [a, b], the generations of those collections). One still running counts to b: the watch can get the
        interpreter inside the collector's own stop callback (Python code: a switch point) before it has recorded the end."""
        ms, gens = 0.0, []
        runs = [] if self._t0 is None else [(self._t0, b, self._gen)]
        for t0, t1, g in list(self.done) + runs:
            lap = min(t1, b) - max(t0, a)
            if lap > 0:
                ms += lap * 1e3
                gens.append(g)
        return round(ms, 1), gens


class StallWatch:
    """`report(ms=, cpu_ms=, load1=, stacks=)` is called (from the watch's thread) for each stall of the process, `report(thread=, ms=, load1=, stacks=)`
    for one of a thread in `beats` while the process ran; `start()`, `stop()`."""

    def __init__(
        self,
        report: Callable[..., object],
        period: float = PERIOD,
        stall_s: float = STALL_S,
        snapshot: Callable[[str], object] | None = None,
    ):
        self.report = report
        self.period = period
        self.stall_s = stall_s
        self.snapshot = snapshot
        self.usage = Usage()
        self.n, self.max_ms = 0, 0.0
        self.recent: collections.deque = collections.deque(maxlen=KEPT)  # (perf_counter of its report, ms, whose)
        self._stop = threading.Event()
        self.thread: threading.Thread | None = None
        self.gc = GcTimes()
        self.beats: dict[
            str, Callable[[], float | None]
        ] = {}  # thread name: the perf_counter of its last beat (None: it is not at its loop), set by the owner
        self._held: dict[
            str, tuple[float, dict]
        ] = {}  # a thread quiet past THREAD_STALL_S: its last beat, every thread's stacks as they were then
        self._grace = 0.0  # perf_counter before which no thread is judged: the whole process was just held
        self._said: set[str] = set()  # held threads already reported as open
        self._looked = 0.0  # perf_counter of the last look at the beats

    def start(self) -> None:
        self._stop.clear()
        self.gc.install()
        self.thread = threading.Thread(target=self._run, name="stall-watch", daemon=True)
        self.thread.start()

    def stop(self) -> None:
        self._stop.set()
        self.gc.remove()
        if self.thread is not None:
            self.thread.join(1.0)

    def _run(self) -> None:
        me = threading.get_ident()
        last, cpu = time.perf_counter(), time.process_time()
        self.usage.note(last)
        while not self._stop.wait(self.period):
            now, cpu_now = time.perf_counter(), time.process_time()
            self.usage.note(now)
            late = now - last - self.period
            if late >= self.stall_s:
                self.n, self.max_ms = self.n + 1, max(self.max_ms, late * 1e3)
                self._keep(late, "process")
                gc_ms, gc_gens = self.gc.within(last, now)
                try:
                    self.report(
                        ms=round(late * 1e3, 1),
                        cpu_ms=round((cpu_now - cpu) * 1e3, 1),
                        load1=round(os.getloadavg()[0], 2),
                        gc_ms=gc_ms,
                        gc_gens=gc_gens,
                        stacks=stacks(me),
                        **self.usage.since(last),
                    )
                    if late >= SNAPSHOT_S and self.snapshot is not None:
                        self.snapshot("process")
                except Exception:  # noqa: BLE001 a watch never takes the hub down; its counts still say what it saw
                    pass
                self._grace = time.perf_counter() + THREAD_STALL_S
            self._threads(me)
            last, cpu = time.perf_counter(), time.process_time()

    def _threads(self, me: int) -> None:
        """A watched thread that has not beaten for THREAD_STALL_S while this one runs is held by something of its own (a lock, a call, the OS),
        which no gap of the whole process says (12-13: the link reader sat 250 ms, the host stopped sending and the G474 faulted on the silence, no stall logged).
        The stacks are taken while it is held; the report comes when it beats again, or at OPEN_S."""
        now = time.perf_counter()
        blind, self._looked = now - self._looked if self._looked else 0.0, now
        for name, beat in list(self.beats.items()):
            try:
                at, held = beat(), self._held.get(name)
                if held is not None and at != held[0]:
                    del self._held[name]
                    self._said.discard(name)
                    ms = (now if at is None else at) - held[
                        0
                    ]  # (no beat since: a link lost, drives off: counted to here)
                    self._silence(name, held, ms, blind_ms=round(blind * 1e3, 1))
                elif held is None and at is not None and now >= self._grace and now - at >= THREAD_STALL_S:
                    self._held[name] = (at, stacks(me))
                    if self.snapshot is not None:
                        self.snapshot(name)
                elif held is not None and name not in self._said and now - held[0] >= OPEN_S:
                    self._said.add(name)
                    self._silence(name, held, now - held[0], open=True)
            except Exception:  # noqa: BLE001 as above
                pass

    def _keep(self, secs: float, who: str) -> None:
        if secs >= THREAD_STALL_S and who in FEEDS:
            self.recent.append((time.perf_counter(), secs * 1e3, who))

    def over(self, secs: float, within: float) -> tuple[float, float, str] | None:
        """The latest stall of at least `secs` s reported within the last `within` s: (ms, s ago, whose); None: none."""
        now = time.perf_counter()
        for at, ms, who in reversed(tuple(self.recent)):
            if now - at < within and ms >= secs * 1e3:
                return ms, now - at, who
        return None

    def _silence(self, name: str, held: tuple[float, dict], secs: float, **more) -> None:
        self._keep(secs, name)
        self.report(
            thread=name,
            ms=round(secs * 1e3, 1),
            load1=round(os.getloadavg()[0], 2),
            stacks=held[1],
            **more,
            **self.usage.since(held[0]),
        )
