"""host/base/stallwatch.py: a C call that keeps the interpreter is a stall the watch reports, with the process's CPU over it (busy, not
descheduled) and the holder's frame; a sleeping process is not one."""

import ast
import asyncio
import os
import signal
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from host.base import stallctx
from host.base.stallctx import Snapshot
from host.base.stallwatch import LoopWatch, StallWatch
from tests.allowance import allowed

ROOT = str(Path(__file__).resolve().parent.parent)


def _until(pred, secs: float = 20.0) -> None:
    """Wait (secs at most) until pred() holds: the watch reports from its own thread, after the fact."""
    end = time.monotonic() + secs
    while not pred() and time.monotonic() < end:
        time.sleep(0.02)


def _hold_the_interpreter() -> int:
    return sum(range(30_000_000))  # (a builtin's C loop: no switch until it returns, ~0.2–0.5 s)


def _ran(r: dict) -> bool:
    """A stall the process made itself: most of its span was this process's CPU (a thread of ours held the interpreter). Near 0 the process was
    not run for the span (the OS, or the machine's load, took the CPU): the watch still reports that gap, its cpu_ms says which kind it is (#510)."""
    return r["cpu_ms"] >= 0.5 * r["ms"]


def test_a_c_call_holding_the_interpreter_is_reported_busy_with_its_frame():
    got: list[dict] = []
    w = StallWatch(lambda **kw: got.append(kw))
    w.start()
    try:
        time.sleep(0.05)
        start = time.process_time()
        _hold_the_interpreter()
        cpu_ms = (time.process_time() - start) * 1e3
        _until(lambda: any(r["cpu_ms"] >= 0.5 * cpu_ms for r in got))
    finally:
        w.stop()
    assert got, "no stall seen"
    # A busy host can deschedule this process even while the C call holds the interpreter.
    worst = max(got, key=lambda r: r["cpu_ms"])
    assert worst["ms"] >= 100 and worst["cpu_ms"] >= 0.5 * cpu_ms, (worst, cpu_ms)
    main = worst["stacks"][threading.main_thread().name]
    assert any("_hold_the_interpreter" in f or "test_a_c_call" in f for f in main), main


_CHILD = """
import sys, time
sys.path.insert(0, sys.argv[1])
from host.base.stallwatch import StallWatch
got = []
w = StallWatch(lambda **kw: got.append({"ms": kw["ms"], "cpu_ms": kw["cpu_ms"]}))
w.start()
print("ready", flush=True)
time.sleep(0.6)
w.stop()
print(repr(got), flush=True)
"""


def test_a_span_the_process_did_not_run_through_has_no_cpu_of_its_own():
    """The evidence _ran reads (#510): a child the parent stops for 0.2 s did not run through that span, and the watch reports it with cpu_ms
    0 (a stopped process gains no CPU, whatever the machine's load); its stall is no stall the process made."""
    child = subprocess.Popen([sys.executable, "-c", _CHILD, str(ROOT)], stdout=subprocess.PIPE, text=True)
    pipe = child.stdout
    assert pipe is not None
    try:
        assert pipe.readline().strip() == "ready"
        os.kill(child.pid, signal.SIGSTOP)
        time.sleep(0.2)
        os.kill(child.pid, signal.SIGCONT)
        out = pipe.read()
    finally:
        if child.poll() is None:
            child.kill()
        child.wait()
    got = ast.literal_eval(out.strip().splitlines()[-1])
    stalls = [r for r in got if r["ms"] >= 150]
    assert stalls and all(not _ran(r) and r["cpu_ms"] < 0.5 for r in stalls), got


def test_an_idle_process_is_no_stall():
    """An idle process makes no stall of its own. A late wake with no CPU of this process in its span is a gap the process did not run through
    (#510: 180-200 ms, cpu_ms 0, on a loaded felix; the cause outside the process is not isolated). The threshold stays STALL_S: a stall this
    code made, with its CPU in the span, fails here."""
    got: list[dict] = []
    w = StallWatch(lambda **kw: got.append(kw))
    w.start()
    time.sleep(0.3)
    w.stop()
    assert [r for r in got if _ran(r)] == [], got


def test_a_long_collection_is_a_stall_and_the_event_says_its_time_was_the_collector():
    """#344: a cyclic collection over many container objects holds the interpreter; the stall carries the collector's ms inside it."""
    import gc

    junk = [
        [i] for i in range(3_000_000)
    ]  # (containers the collector walks: ~87 ms on felix at 3 M, ~29 ms at 1 M: under STALL_S, no stall)
    got: list[dict] = []
    w = StallWatch(lambda **kw: got.append(kw))
    w.start()
    try:
        time.sleep(0.05)
        gc.collect()
        time.sleep(0.05)
        _until(lambda: got)
    finally:
        w.stop()
        del junk
    assert got, "no stall seen"
    worst = max(got, key=lambda r: r["ms"])
    assert worst["gc_gens"] == [2] and worst["gc_ms"] >= 0.5 * worst["ms"], worst
    assert (
        w.gc.n >= 1 and w.gc.max_ms >= worst["gc_ms"] - 0.05
    )  # (the event's gc_ms is rounded to 0.1 ms; max_ms is not)


def test_a_stall_with_no_collection_says_none():
    got: list[dict] = []
    w = StallWatch(lambda **kw: got.append(kw))
    w.start()
    try:
        time.sleep(0.05)
        _hold_the_interpreter()
        time.sleep(0.05)
    finally:
        w.stop()
    assert got and all(r["gc_ms"] == 0.0 and r["gc_gens"] == [] for r in got if r["ms"] >= 100), got


def test_a_held_event_loop_is_reported_with_where_it_was_held_and_an_idle_one_is_not():
    """#807: a call that blocks the loop with the interpreter let go (time.sleep here) stalls no thread, so StallWatch is silent."""
    seen: list = []

    def blocking_call():
        time.sleep(0.6)

    async def go():
        task = asyncio.create_task(LoopWatch(lambda **f: seen.append(f), beat=0.02, stall_s=0.3).run())
        await asyncio.sleep(0.5)
        assert not seen
        blocking_call()
        await asyncio.sleep(0.2)
        task.cancel()

    asyncio.run(go())
    assert len(seen) == 1 and seen[0]["ms"] >= 500 and any("blocking_call" in row for row in seen[0]["stack"])


def test_a_watched_thread_stuck_on_a_lock_is_reported_with_its_frame_while_the_process_runs():
    got: list[dict] = []
    w = StallWatch(lambda **kw: got.append(kw))
    lock, stop = threading.Lock(), threading.Event()
    beat: list[float | None] = [None]

    def pumping():
        while not stop.is_set():
            beat[0] = time.perf_counter()
            with lock:
                pass
            time.sleep(0.005)

    w.beats = {"reader": lambda: beat[0]}
    th = threading.Thread(target=pumping, name="reader")
    w.start()
    th.start()
    try:
        time.sleep(0.05)
        with lock:
            time.sleep(0.4)  # (the lock is held asleep: the process runs, only the reader does not)
        _until(lambda: any(r.get("thread") == "reader" for r in got), 5)
    finally:
        stop.set()
        th.join()
        w.stop()
    r = next(r for r in got if r.get("thread") == "reader")
    assert r["ms"] >= 300, r
    assert any("pumping" in f for f in r["stacks"]["reader"]), r


def test_a_silence_with_no_beat_after_it_is_still_reported_with_the_counters_and_asks_for_the_picture():
    """#945: the last TARGET with the drives on. The G474 holds on the silence and, long enough, lets the drives go: no further beat comes."""
    got: list[dict] = []
    asked: list[str] = []
    w = StallWatch(lambda **kw: got.append(kw), snapshot=asked.append)
    beat: list[float | None] = [None]
    w.beats = {"target": lambda: beat[0]}
    w.start()
    try:
        time.sleep(0.05)
        beat[0] = time.perf_counter()
        _until(lambda: "target" in asked, 5)
        time.sleep(0.2)
        beat[0] = None
        _until(lambda: any(r.get("thread") == "target" for r in got), 5)
    finally:
        w.stop()
    r = next(r for r in got if r.get("thread") == "target")
    assert r["ms"] >= 200 and {"majflt", "csw", "core_wait_ms", "blind_ms", "stacks"} <= set(r), r
    assert r.get("thermal") in ((0, 1, 2, 3, 4) if sys.platform == "darwin" else (None,)), (
        r
    )  # the SoC's thermal pressure beside the stall
    assert asked.count("target") == 1, asked


def test_a_silence_that_does_not_end_is_reported_while_it_is_still_open():
    got: list[dict] = []
    w = StallWatch(lambda **kw: got.append(kw))
    at = time.perf_counter()
    w.beats = {"target": lambda: at}
    w.start()
    try:
        _until(lambda: any(r.get("open") for r in got), 5)
        time.sleep(0.1)
    finally:
        w.stop()
    said = [r for r in got if r.get("thread") == "target"]
    assert len(said) == 1 and said[0]["open"] and said[0]["ms"] >= 1000 and said[0]["stacks"], said


def test_a_snapshot_says_our_threads_the_busiest_processes_and_the_pager_once_in_a_while():
    got: list[dict] = []
    s = Snapshot(lambda **kw: got.append(kw))
    s.take("target")
    s.take("process")  # (within EVERY_S: the same picture)
    _until(lambda: got, 10)
    time.sleep(0.2)
    assert len(got) == 1 and got[0]["context"] == "target", got
    assert all(len(got[0][k]) > 1 for k in ("threads", "processes", "vm")), got


@pytest.mark.timing
@pytest.mark.skipif(sys.platform != "darwin", reason="the kernel's runnable time is read from macOS's proc_pid_rusage")
@allowed(gap=1284, why="the runnable time is read from macOS's proc_pid_rusage: it runs on darwin only")
def test_a_spinning_thread_alone_has_not_waited_for_a_core():
    """`core_wait_ms` is the wait, not the runnable time the kernel counts, which includes running: a layout or unit slip shows as the
    spin's own time (or as garbage)."""
    wait = stallctx.core_wait()
    a, end = wait(), time.perf_counter() + 0.2
    while time.perf_counter() < end:
        pass
    assert -0.01 <= wait() - a < 0.15, wait() - a
