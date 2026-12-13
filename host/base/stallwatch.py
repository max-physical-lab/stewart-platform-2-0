"""The hub process's run gaps (#342): a thread that wakes every PERIOD s and, when its own wake comes STALL_S or more late, reports one
`process_stall` event: how long no Python thread of this process let it run, the process's CPU seconds over that span (near the span: a thread
of ours was busy, holding the interpreter; near 0: the process was not run, the machine's other load or the OS), the 1-minute load, and each
thread's innermost frames at the moment it got back in (the holder's call is where it let go). Cheap: one sleep every PERIOD s.

There is no dump during a stall: faulthandler's timer (dump_traceback_later) walks the running threads' frames without the interpreter,
and on 12-05 its C thread spun in that walk (_PyFrame_SafeGetCode, its dump cut off mid-line) while every Python thread waited: the REAL
hub stopped answering and took SIGKILL to stop (#372). The stacks taken when the watch gets back in (under the interpreter) are the record.

Each stall also carries `gc_ms`, `gc_gens`: the cyclic collector's time inside its span, and the generations it ran (gc.callbacks times every
collection: the dumps show a different thread each time, which a collection run by whichever thread allocated would; #344).

A generation-2 collection of GC_DIAG_S or more is diagnosed (#496): the stall that holds for it carries `gc2` — the collection's duration(s), the
collector's counts (gc.get_count) and a census of the tracked objects (census(): counts per type, the largest containers and what they hold),
so the next stall names the container that makes the collection slow. The census runs only for such a collection, once, in the watch's thread
after the stall is over; the collector's callback does one comparison per collection and nothing else.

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

from host.base.rate import HOST_HZ

PERIOD = 0.005  # s between wakes
STALL_S = 0.04  # s late that is a stall: over half of the G474's USB_FAULT silence budget less the worst loop gap (host/link/linkio.py REAL_WRITE_TIMEOUT 0.08)
GC_TICKS = 32  # host ticks: a generation-2 collection this long holds the loop as long as a stall does (32 / 800 Hz = STALL_S)
GC_DIAG_S = GC_TICKS / HOST_HZ  # s: a generation-2 collection at least this long is diagnosed (gc2)
THREAD_STALL_S = 0.1  # s without a beat before a watched thread's stacks are taken: the link reader's pump waits at most a quarter of LINK_TIMEOUT (12.5 ms)
# and the G474 faults after 250 ms of host silence
TOP = 8  # the census names this many of the commonest types and the largest containers
SIZED = (list, dict, set, tuple, collections.deque)  # the containers whose length is their size (exact types: a subclass may not be sized so)
FRAMES = 4  # innermost frames kept per thread
LOOP_BEAT = 0.1  # s between the event loop's beats
LOOP_STALL_S = 0.5  # s late: half of the second the watchdog waits for /api/deploy (tools/lanewatch.sh)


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
    while f is not None and len(rows) < FRAMES:  # (the frames' own fields: no source lines read, which traceback's extract does through linecache)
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


def census(top: int = TOP) -> dict:
    """What the process holds now, from the tracked objects (gc.get_objects(): the frozen heap is not among them, so this is the session's
    own): the count per type, the `top` largest containers (len; the type of their first item) and the collector's counts. Read under the
    interpreter; the object list is dropped on return."""
    objs = gc.get_objects()
    try:
        by_type = collections.Counter(map(type, objs))  # (in C: a generator expression per object cost as much again)
        # the top containers by hand: heapq.nlargest(key=len) makes a tuple per container, and tuples are the collector's own
        # (a census of a few hundred thousand containers then ran collections of its own: 0.8 s at 300 k, against ~0.1 s here)
        lens: list[int] = []
        held: list = []
        for o in objs:
            if type(o) in SIZED:
                n = len(o)
                if len(lens) < top or n > lens[-1]:
                    i = len(lens)
                    while i and lens[i - 1] < n:
                        i -= 1
                    lens.insert(i, n)
                    held.insert(i, o)
                    del lens[top:], held[top:]
        rows = []
        for o in held:
            first = next(iter(o), None) if len(o) else None
            rows.append({"type": type(o).__name__, "len": len(o), "first": type(first).__name__ if len(o) else None})
        types = [(t.__name__, n) for t, n in by_type.most_common(top)]
        return {"tracked": len(objs), "types": types, "largest": rows, "gc_count": list(gc.get_count())}
    finally:
        del objs


class GcTimes:
    """Every cyclic collection's (start, end, generation) on time.perf_counter, the last KEEP; `install()`, `remove()`. A generation-2
    collection of GC_DIAG_S or more is also kept in `long` (start, end, not yet diagnosed), for `diagnose()`."""

    KEEP = 512
    KEEP_LONG = 64

    def __init__(self) -> None:
        self.done: collections.deque = collections.deque(maxlen=self.KEEP)
        self.long: collections.deque = collections.deque(maxlen=self.KEEP_LONG)
        self._t0: float | None = None  # a collection's start while it runs
        self._gen = None
        self.n, self.max_ms = 0, 0.0

    def __call__(self, phase: str, info: dict) -> None:
        if phase == "start":
            self._gen, self._t0 = info.get("generation"), time.perf_counter()
        elif self._t0 is not None:
            t1 = time.perf_counter()
            self.done.append((self._t0, t1, self._gen))
            if self._gen == 2 and t1 - self._t0 >= GC_DIAG_S:
                self.long.append([self._t0, t1, True])  # (its start names the event: diagnose() reports it once)
            self.n, self.max_ms, self._t0 = self.n + 1, max(self.max_ms, (t1 - self._t0) * 1e3), None

    def running_gen2(self) -> bool:
        """A generation-2 collection has started and its stop callback has not finished recording it. The callback runs Python code, a
        switch point: the watch thread gets the interpreter inside it most of the time, so a stall that overlaps one waits a period for
        the record (StallWatch._run)."""
        return self._t0 is not None and self._gen == 2

    def diagnose(self, a: float, b: float) -> list[float] | None:
        """The durations (ms) of the long generation-2 collections inside [a, b] that no stall has reported yet, marked reported; None when
        there are none (the idle case, and every stall after the first of its collection)."""
        ms = []
        for rec in list(self.long):
            t0, t1, fresh = rec
            if fresh and t0 < b and t1 > a:
                rec[2] = False
                ms.append(round((t1 - t0) * 1e3, 1))
        return ms or None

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

    def __init__(self, report: Callable[..., object], period: float = PERIOD, stall_s: float = STALL_S):
        self.report, self.period, self.stall_s = report, period, stall_s
        self.n, self.max_ms = 0, 0.0
        self._stop = threading.Event()
        self.thread: threading.Thread | None = None
        self.gc = GcTimes()
        self.beats: dict[str, Callable[[], float | None]] = {}  # thread name: the perf_counter of its last beat (None: it is not at its loop), set by the owner
        self._held: dict[str, tuple[float, dict]] = {}  # a thread quiet past THREAD_STALL_S: its last beat, every thread's stacks as they were then
        self._grace = 0.0  # perf_counter before which no thread is judged: the whole process was just held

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
        while not self._stop.wait(self.period):
            now, cpu_now = time.perf_counter(), time.process_time()
            late = now - last - self.period
            if late >= self.stall_s:
                self.n, self.max_ms = self.n + 1, max(self.max_ms, late * 1e3)
                gc_ms, gc_gens = self.gc.within(last, now)
                fields = {}
                try:  # (#496: the census of what a long generation-2 collection held, once per collection)
                    if self.gc.running_gen2():
                        self._stop.wait(self.period)  # (the collector's stop callback records it once this thread lets go)
                    if (gc2_ms := self.gc.diagnose(last, now)) is not None:
                        fields["gc2"] = {"ms": gc2_ms, **census()}
                except Exception:  # noqa: BLE001 a census that fails is not a reason to lose the stall
                    pass
                try:
                    self.report(
                        ms=round(late * 1e3, 1),
                        cpu_ms=round((cpu_now - cpu) * 1e3, 1),
                        load1=round(os.getloadavg()[0], 2),
                        gc_ms=gc_ms,
                        gc_gens=gc_gens,
                        stacks=stacks(me),
                        **fields,
                    )
                except Exception:  # noqa: BLE001 a watch never takes the hub down; its counts still say what it saw
                    pass
                self._grace = time.perf_counter() + THREAD_STALL_S
            self._threads(me)
            last, cpu = time.perf_counter(), time.process_time()

    def _threads(self, me: int) -> None:
        """A watched thread that has not beaten for THREAD_STALL_S while this one runs is held by something of its own (a lock, a call, the OS),
        which no gap of the whole process says (12-13: the link reader sat 250 ms, the host stopped sending and the G474 faulted, no stall logged).
        The stacks are taken while it is held; the report comes when it beats again."""
        now = time.perf_counter()
        for name, beat in list(self.beats.items()):
            try:
                at, held = beat(), self._held.get(name)
                if held is not None and at != held[0]:
                    del self._held[name]
                    if at is not None:
                        self.report(thread=name, ms=round((at - held[0]) * 1e3, 1), load1=round(os.getloadavg()[0], 2), stacks=held[1])
                elif held is None and at is not None and now >= self._grace and now - at >= THREAD_STALL_S:
                    self._held[name] = (at, stacks(me))
            except Exception:  # noqa: BLE001 as above
                pass
