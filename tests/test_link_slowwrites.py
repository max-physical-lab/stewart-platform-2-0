"""#495: the link's slow writes are counted per window (host/link/slowwrite.py), not logged one line each. The window's count, longest and
sum equal what the per-write lines held, by message; a write over SLOW_WRITE_LINE is still its own line; a window open when the link
closes is written. The per-write reference is computed here from the same writes (the HEAD code wrote one `slow_write` per write)."""

from __future__ import annotations

import random
import threading
from collections import Counter

import numpy as np

from host.link import wire
from host.link.calmodel import IDENTITY
from host.link.linkcore import SLOW_WRITE, SLOW_WRITE_LINE, LinkCore
from host.link.linkio import Clock, EventLog
from host.link.slowwrite import SlowWrites
from tests.linkkit import StubPipe


class FakeClock:
    def __init__(self):
        self.t = 0.0

    def now(self) -> float:
        return self.t


class ListLog:
    def __init__(self, clock):
        self.clock, self.out = clock, []

    def add(self, kind, **fields):
        ev = {"t": round(self.clock.now(), 6), "kind": kind, **fields}
        self.out.append(ev)
        return ev


def _slow(clock, log=None):
    log = log or ListLog(clock)
    return SlowWrites(log, clock, SLOW_WRITE, SLOW_WRITE_LINE), log


def _windows(log):
    return [e for e in log.out if e["kind"] == "slow_writes"]


def _lines(log):
    return [e for e in log.out if e["kind"] == "slow_write"]


def test_the_windows_hold_what_the_per_write_lines_held():
    """Random writes over 40 link seconds (the reader's pump emulated at each window's end): the count, the longest, the sum in exact
    hundredths and the count by message equal the per-write reference; the own lines are exactly the writes over SLOW_WRITE_LINE."""
    rng = random.Random(495)
    clock = FakeClock()
    sw, log = _slow(clock)
    ref = []  # (ms, msg) of every write over SLOW_WRITE: what the per-write line held
    t = 0.0
    while t < 40.0:
        t += rng.expovariate(4.0)  # about 4 writes a second, as the felix log has
        slow = rng.choice([0.0015, 0.0021, 0.003, 0.0049, 0.0199, 0.0203, 0.05, 0.14])
        msg = rng.choice(["Target", "Target", "Power"])
        while sw._start is not None and sw._start + sw.window_s <= t:  # the pump's due() at the window's end
            clock.t = sw._start + sw.window_s + 1e-9  # (float: start + 1.0 - start can fall just short of 1.0)
            sw.due()
        clock.t = t
        sw.note(slow, msg, t)
        if slow > SLOW_WRITE:
            ref.append((round(slow * 1e3, 2), msg))
    clock.t = t + 2.0
    sw.due()
    sw.flush()
    wins = _windows(log)
    assert sum(w["n"] for w in wins) == len(ref) > 100
    assert max(w["max_ms"] for w in wins) == max(ms for ms, _ in ref)
    assert sum(round(w["sum_ms"] * 100) for w in wins) == sum(round(ms * 100) for ms, _ in ref)
    got_msg = Counter()
    for w in wins:
        got_msg.update(w["by_msg"])
    assert got_msg == Counter(m for _, m in ref)
    assert [(e["ms"], e["msg"]) for e in _lines(log)] == [(ms, m) for ms, m in ref if ms / 1e3 > SLOW_WRITE_LINE]
    assert len(wins) < len(ref) / 2  # one line a window, not a line a write


def test_a_window_closes_one_second_after_it_opens_and_a_quiet_link_still_writes_it():
    clock = FakeClock()
    sw, log = _slow(clock)
    clock.t = 0.0
    sw.note(0.003, "Target", 0.0)
    clock.t = 0.2
    sw.note(0.004, "Target", 0.2)
    clock.t = 0.99
    sw.due()
    assert _windows(log) == []  # not yet a second
    clock.t = 1.0
    sw.due()  # the pump, with no write since
    (w,) = _windows(log)
    assert (w["n"], w["max_ms"], w["sum_ms"], w["since"], w["by_msg"]) == (2, 4.0, 7.0, 0.0, {"Target": 2})
    sw.due()
    assert len(_windows(log)) == 1  # nothing open: nothing written


def test_a_write_that_opens_a_new_window_closes_the_old_one_first():
    clock = FakeClock()
    sw, log = _slow(clock)
    sw.note(0.003, "Target", 0.0)
    sw.note(0.003, "Target", 1.5)  # the old window is over: written, the new one opens at 1.5
    assert [w["n"] for w in _windows(log)] == [1]
    sw.flush()
    assert [w["n"] for w in _windows(log)] == [1, 1]


def test_flush_writes_the_open_window_at_close_and_an_empty_one_is_not_written():
    clock = FakeClock()
    sw, log = _slow(clock)
    sw.flush()
    assert log.out == []
    sw.note(0.0025, "Target", 3.0)
    sw.flush()
    (w,) = _windows(log)
    assert w["n"] == 1 and sw._start is None


def test_a_write_at_or_under_the_count_threshold_is_not_counted_and_a_line_is_only_over_the_line_threshold():
    clock = FakeClock()
    sw, log = _slow(clock)
    sw.note(SLOW_WRITE, "Target", 0.0)
    sw.note(SLOW_WRITE_LINE, "Target", 0.0)  # counted, not its own line
    sw.note(SLOW_WRITE_LINE + 0.0001, "Target", 0.0)  # counted and its own line
    assert [e["ms"] for e in _lines(log)] == [20.1]
    sw.flush()
    assert _windows(log)[0]["n"] == 2


def test_writes_from_many_threads_are_all_counted():
    clock = FakeClock()
    sw, log = _slow(clock)

    def writer():
        for _ in range(3000):
            sw.note(0.0031, "Target", 0.0)  # the clock stands still: one window, nothing closes it

    threads = [threading.Thread(target=writer) for _ in range(4)]
    for th in threads:
        th.start()
    for th in threads:
        th.join()
    sw.flush()
    assert sum(w["n"] for w in _windows(log)) == 12000


def _core(pipe: StubPipe) -> LinkCore:
    clock = Clock()
    core = LinkCore(connect=lambda: pipe, calib=IDENTITY, clock=clock, log=EventLog(clock=clock), link_timeout=0.5)
    core.tp = pipe
    return core


def test_a_slow_write_through_the_link_is_counted_and_a_long_one_is_also_a_line():
    """Writes of ~3 ms are counted and not lined. On a loaded host one can stall past the line threshold (felix, 186 ms, #495): that
    one is a line too, so the lines are checked against the threshold, and the windows by their sums (a window may close mid-run)."""
    pipe = StubPipe(write_delay=0.003)  # every write takes ~3 ms: counted
    core = _core(pipe)
    for _ in range(3):
        core.write(wire.Target(1.0, np.zeros(6)))
    core.slow.flush()
    wins = core.log.events("slow_writes")
    assert sum(w["n"] for w in wins) == 3 and sum(w["by_msg"].get("Target", 0) for w in wins) == 3
    assert max(w["max_ms"] for w in wins) >= 3.0
    assert all(e["ms"] > SLOW_WRITE_LINE * 1e3 for e in core.log.events("slow_write"))
    lines_before = len(core.log.events("slow_write"))
    pipe.write_delay = 0.025  # one 25 ms write: its own line as well
    core.write(wire.Target(1.0, np.zeros(6)))
    lines = core.log.events("slow_write")
    assert len(lines) == lines_before + 1 and lines[-1]["ms"] >= 25.0 and lines[-1]["msg"] == "Target"
