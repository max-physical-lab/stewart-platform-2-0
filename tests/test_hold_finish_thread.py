"""Item 6: a hold that ends a trial returns without waiting for the trial's finish (its judge and the ladder's F_FULLFSYNC, up to ~260 ms
measured): the finish runs on its own thread, so a Stop that holds on the StopQueue thread is not delayed by the fsync. The evidence
message still comes, from that thread."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any, cast

import pytest
from host.served import realmodes, reallive
from tests.livestub import real_live


@pytest.mark.timing  # a latency claim: the hold returns before the slow write (a speed; oscar's clock)
def test_a_hold_that_ends_a_trial_returns_before_the_slow_ladder_write(monkeypatch):
    slow_done = threading.Event()
    emitted: list[dict] = []

    def slow_finish(tr, mt, ended, sig, kind, store, overrun):
        time.sleep(0.5)  # the Ladder's fsync, as measured on the real machine (up to ~260 ms; slowed here)
        slow_done.set()
        return SimpleNamespace(ok=True)

    monkeypatch.setattr(realmodes, "finish", slow_finish)
    monkeypatch.setattr(realmodes, "store_path", lambda kind: "x")
    host = SimpleNamespace(ticks=(), mode=None, setpoint=None, t=1.0, trim=None)
    runner = SimpleNamespace(lock=threading.RLock(), since=lambda mark: {"overruns": 0, "ticks": 1}, mark=lambda: 0)
    live: Any = real_live(None, emitted.append)  # the constructor's own fields (no lagging fixture: tests/livestub.py)
    live.session = SimpleNamespace(host=host, runner=runner, mode="trial", log=SimpleNamespace(add=lambda *a, **k: None))
    live.trial = SimpleNamespace(over=lambda t: False, stage="s", mode="balance", record=None)
    live.meter, live.trial_mark, live.trial_sig, live.hold_tap = None, 0, "sig", None
    live.completed, live.recording, live.started_by = 0.0, None, None
    live.spec = SimpleNamespace(kind="real")
    live.lease = SimpleNamespace(holder=None)
    t0 = time.monotonic()
    reallive.RealLive.hold(cast(Any, live), why="stopped by the page")
    elapsed = time.monotonic() - t0
    assert elapsed < 0.25, f"the hold waited {elapsed:.2f} s for the trial's finish"
    assert slow_done.wait(3.0), "the finish never ran"
    deadline = time.monotonic() + 2.0
    while not any(m["type"] == "trial" for m in emitted) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert any(m["type"] == "trial" for m in emitted), "the evidence message did not come from the finish thread"


def test_after_the_shutdown_closes_the_finishers_a_trial_ending_is_finished_on_the_holds_own_thread(monkeypatch):
    """Round 9 nit 7: the shutdown closes the finish list and joins what it holds; a hold after that finishes its trial on its own thread (no
    thread can start after the join), while a hold before it starts a tracked finish thread."""
    ran_on: list = []
    monkeypatch.setattr(
        realmodes, "finish_trial", lambda live_, tr, mt, ended, sig, kind, overrun, ht, trim, trial_done: ran_on.append(threading.current_thread())
    )
    runner = SimpleNamespace(lock=threading.RLock(), since=lambda mark: {"overruns": 0, "ticks": 1}, mark=lambda: 0)
    live: Any = real_live(None, lambda m: None)
    live.session = SimpleNamespace(
        ticks=(),
        host=SimpleNamespace(ticks=(), mode=None, setpoint=None, t=1.0, trim=None),
        runner=runner,
        mode="trial",
        log=SimpleNamespace(add=lambda *a, **k: None),
    )
    live.spec = SimpleNamespace(kind="real")

    def trial_ends():
        live.trial = SimpleNamespace(over=lambda t: False, stage="s", mode="balance", record=None)
        live.trial_mark, live.trial_sig = 0, "sig"
        reallive.RealLive.hold(cast(Any, live), why="stopped by the page")

    trial_ends()
    assert len(live.finish_threads) == 1, "before the shutdown the finish is a tracked thread of its own"
    live.finish_threads[0].join(3)
    assert ran_on and ran_on[0] is not threading.current_thread(), "the finish ran on the hold's thread"
    closed = realmodes.close_finishers(live)
    assert len(closed) == 1, "the close did not hand back the finish it must join"
    trial_ends()
    assert ran_on[-1] is threading.current_thread(), "after the close a finish was started on a new thread (after the join)"
    assert len(live.finish_threads) == 1, "a finish thread was tracked after the list was closed"
