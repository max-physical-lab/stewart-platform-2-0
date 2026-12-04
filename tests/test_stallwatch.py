"""host/base/stallwatch.py: a C call that keeps the interpreter is a stall the watch reports, with the process's CPU over it (busy, not
descheduled) and the holder's frame; a sleeping process is not one."""

import threading
import time

from host.base.stallwatch import StallWatch


def _hold_the_interpreter() -> int:
    return sum(range(30_000_000))  # (a builtin's C loop: no switch until it returns, ~0.2–0.5 s)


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
    assert worst["ms"] >= 100 and worst["cpu_ms"] >= 0.5 * worst["ms"], worst  # (the process ran: one of its threads held it)
    main = worst["stacks"][threading.main_thread().name]
    assert any("_hold_the_interpreter" in f or "test_a_c_call" in f for f in main), main


def test_an_idle_process_is_no_stall():
    got: list[dict] = []
    w = StallWatch(lambda **kw: got.append(kw))
    w.start()
    time.sleep(0.3)
    w.stop()
    assert got == [] and w.n == 0


def test_the_trace_catches_the_holder_while_it_holds(tmp_path):
    trace = tmp_path / "stalls.log"
    w = StallWatch(lambda **kw: None, trace=trace)
    w.start()
    try:
        time.sleep(0.05)
        _hold_the_interpreter()
        time.sleep(0.05)
    finally:
        w.stop()
    text = trace.read_text()
    assert "Timeout" in text and "_hold_the_interpreter" in text and "--- stall 1:" in text, text[:2000]
