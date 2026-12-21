"""Concurrency guarantee for SessionEnd.die (N4)."""

from __future__ import annotations

import threading
from types import SimpleNamespace

from host.served.realend import SessionEnd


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
