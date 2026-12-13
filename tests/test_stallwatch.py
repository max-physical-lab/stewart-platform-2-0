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

from host.base.stallwatch import LoopWatch, StallWatch

ROOT = str(Path(__file__).resolve().parent.parent)


def _until(pred, secs: float = 20.0) -> None:
    """Wait (secs at most) until pred() holds: a long collection's stall is reported after its census, which takes a while."""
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
        _hold_the_interpreter()
        time.sleep(0.05)
    finally:
        w.stop()
    assert got, "no stall seen"
    worst = max(got, key=lambda r: r["ms"])
    assert worst["ms"] >= 100 and _ran(worst), worst  # (the process ran: one of its threads held it)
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


@pytest.mark.skipif(not hasattr(signal, "SIGSTOP"), reason="a POSIX process can be stopped and continued")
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

    junk = [[i] for i in range(3_000_000)]  # (containers the collector walks: ~87 ms on felix at 3 M, ~29 ms at 1 M: under GC_DIAG_S's 40 ms, no stall)
    got: list[dict] = []
    w = StallWatch(lambda **kw: got.append(kw))
    w.start()
    try:
        time.sleep(0.05)
        gc.collect()
        time.sleep(0.05)
        _until(lambda: got)  # (a long collection's stall is reported after its census: wait for the report, then stop)
    finally:
        w.stop()
        del junk
    assert got, "no stall seen"
    worst = max(got, key=lambda r: r["ms"])
    assert worst["gc_gens"] == [2] and worst["gc_ms"] >= 0.5 * worst["ms"], worst
    assert w.gc.n >= 1 and w.gc.max_ms >= worst["gc_ms"] - 0.05  # (the event's gc_ms is rounded to 0.1 ms; max_ms is not)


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


def test_a_long_generation_2_collection_is_diagnosed_once_and_names_its_largest_container():
    """#496: the stall that holds for a generation-2 collection of GC_DIAG_S or more carries `gc2` (its duration, the collector's counts and
    the census); the census names the 3 M-item list that made it slow, and no other stall of that collection carries it again."""
    import gc

    from host.base.stallwatch import GC_DIAG_S

    junk = [[i] for i in range(3_000_000)]  # (a full collection of this is ~87 ms on felix: at or over GC_DIAG_S, and 1 M (~29 ms) is under it)
    got: list[dict] = []
    w = StallWatch(lambda **kw: got.append(kw))
    w.start()
    try:
        time.sleep(0.05)
        gc.collect()
        time.sleep(0.05)
        _until(lambda: any("gc2" in r for r in got))
    finally:
        w.stop()
        del junk
    with_gc2 = [r for r in got if "gc2" in r]
    assert len(with_gc2) == 1, [r["ms"] for r in got]
    gc2 = with_gc2[0]["gc2"]
    assert gc2["ms"] and max(gc2["ms"]) >= GC_DIAG_S * 1e3, gc2["ms"]
    assert gc2["largest"][0]["len"] >= 1_000_000 and gc2["largest"][0]["type"] == "list" and gc2["largest"][0]["first"] == "list", gc2["largest"][:2]
    assert gc2["tracked"] > 1_000_000 and dict(gc2["types"])["list"] > 1_000_000 and len(gc2["gc_count"]) == 3, gc2


def test_a_hold_with_no_long_generation_2_collection_carries_no_census():
    got: list[dict] = []
    w = StallWatch(lambda **kw: got.append(kw))
    w.start()
    try:
        time.sleep(0.05)
        _hold_the_interpreter()
        time.sleep(0.05)
    finally:
        w.stop()
    assert got and all("gc2" not in r for r in got), got


def test_diagnose_reports_each_long_collection_once():
    from host.base.stallwatch import GcTimes

    g = GcTimes()
    g.long.append([10.0, 10.05, True])  # (a 50 ms generation-2 collection starting at 10 s)
    assert g.diagnose(9.0, 10.02) == [50.0]  # the span overlaps it
    assert g.diagnose(9.0, 10.02) is None  # reported: a later stall of the same collection does not repeat it
    g.long.append([20.0, 20.05, True])
    assert g.diagnose(9.0, 10.02) is None and g.diagnose(19.0, 21.0) == [50.0]


def test_census_lists_the_largest_containers_first():
    from host.base.stallwatch import census

    keep = [list(range(5)), list(range(50)), {i: i for i in range(20)}]
    c = census(top=3)
    assert [r["len"] for r in c["largest"]] == sorted((r["len"] for r in c["largest"]), reverse=True)
    assert c["largest"][0]["len"] >= 50 and len(c["gc_count"]) == 3 and c["tracked"] > 0
    del keep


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
