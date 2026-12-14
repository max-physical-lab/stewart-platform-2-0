"""Concurrency guarantees for LoopStats (N6) and SessionEnd.die (N4)."""

from __future__ import annotations

import sys
import threading
from types import SimpleNamespace

from host.served.realend import SessionEnd
from host.served.loopstats import LoopStats


def test_loopstats_concurrent_observe_window_summary_and_mark_never_asserts():
    """N6: concurrent tick observations, window/summary p99 reads, and mark() resets never observe n != sum(hist)."""
    stats = LoopStats(800.0)
    errors: list[BaseException] = []
    done = threading.Event()
    start = threading.Barrier(2)
    reads = 0
    old_interval = sys.getswitchinterval()

    def writer() -> None:
        try:
            start.wait(5.0)
            for k in range(2500):
                stats.observe(0.00125 + (k % 7) * 0.0001)
                if k % 250 == 0:
                    stats.mark()
        except BaseException as e:
            errors.append(e)
        finally:
            done.set()

    def reader() -> None:
        nonlocal reads
        try:
            start.wait(5.0)
            while not done.is_set():
                s = stats.summary()
                w = stats.window()
                assert s["loops"] >= 0 and w["loops"] >= 0
                reads += 1
        except BaseException as e:
            errors.append(e)

    try:
        sys.setswitchinterval(0.0002)
        rt = threading.Thread(target=reader)
        wt = threading.Thread(target=writer)
        rt.start()
        wt.start()
        wt.join(10.0)
        rt.join(10.0)
        assert not wt.is_alive() and not rt.is_alive()
    finally:
        sys.setswitchinterval(old_interval)

    assert not errors
    assert reads > 0
    assert stats.summary()["loops"] == 2500


def test_session_end_die_emits_fatal_and_spawns_shutdown_exactly_once(monkeypatch):
    """N4: concurrent threads entering SessionEnd.die() simultaneously emit fatal and spawn real-close exactly once."""
    emitted: list[dict] = []
    shutdown_calls: list[int] = []
    shutdown_done = threading.Event()
    stop_ev, wake_ev = threading.Event(), threading.Event()
    reentered = False

    def emit(msg: dict) -> None:
        nonlocal reentered
        emitted.append(msg)
        if not reentered:
            reentered = True
            end.die("reentrant-from-out")  # must not deadlock: _die_lock is released before _out

    owner = SimpleNamespace(fatal=False, _stop=stop_ev, _wake=wake_ev, _out=emit)
    end = SessionEnd(owner, lambda: None)

    def fake_shutdown() -> None:
        shutdown_calls.append(1)
        shutdown_done.set()

    monkeypatch.setattr(end, "shutdown", fake_shutdown)
    n_threads = 8
    barrier = threading.Barrier(n_threads)
    errors: list[BaseException] = []

    def worker(idx: int) -> None:
        try:
            barrier.wait(5.0)
            end.die(f"boom-{idx}")
        except BaseException as e:
            errors.append(e)

    threads = [threading.Thread(target=worker, args=(i,)) for i in range(n_threads)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10.0)
        assert not t.is_alive()
    assert shutdown_done.wait(5.0)
    assert not errors
    assert owner.fatal is True
    assert stop_ev.is_set() and wake_ev.is_set()
    assert len(shutdown_calls) == 1
    assert [m["type"] for m in emitted] == ["fatal", "error"]
