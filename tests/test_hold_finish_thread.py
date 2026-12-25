"""Item 6: a hold that ends a trial returns without waiting for the trial's finish (its verdict, and a file written with a full sync): the
finish runs on its own thread, so a Stop that holds on the StopQueue thread is not delayed by it. The trial's message still comes, from
that thread."""

from __future__ import annotations

import threading
import time
from types import SimpleNamespace
from typing import Any, cast

import pytest
from host.safety.trialmeter import Trial
from host.served import realmodes, reallive
from tests.livestub import real_live, session_stub
from tests.livestub import LeaseStub
from tests.livestub import runner_stub


@pytest.mark.timing  # a latency claim: the hold returns before the slow write (a speed; oscar's clock)
def test_a_hold_that_ends_a_trial_returns_before_its_slow_finish(monkeypatch):
    slow_done = threading.Event()
    emitted: list[dict] = []

    finish = realmodes.finish_trial

    def slow_finish(*a):
        time.sleep(0.5)  # a full sync, as measured on the real machine (up to ~260 ms; slowed here)
        slow_done.set()
        finish(*a)

    monkeypatch.setattr(realmodes, "finish_trial", slow_finish)
    host = SimpleNamespace(ticks=(), mode=None, setpoint=None, t=1.0, trim=None)
    runner = runner_stub(lock=threading.RLock(), since=lambda mark: {"overruns": 0, "ticks": 1}, mark=lambda: 0)
    live: Any = real_live(None, emitted.append)  # the constructor's own fields (no lagging fixture: tests/livestub.py)
    live.session = session_stub(host=host, runner=runner, mode="trial")
    live.trials.trial = Trial("balance", "S1", 0.25, 0.0, 10.0)
    live.trials.meter, live.trials.mark = None, 0
    live.recs.recording, live.started_by = None, None
    live.spec = SimpleNamespace(kind="real")
    live.lease = LeaseStub(holder=None)
    t0 = time.monotonic()
    reallive.RealLive.hold(cast(Any, live), why="stopped by the page")
    elapsed = time.monotonic() - t0
    assert elapsed < 0.25, f"the hold waited {elapsed:.2f} s for the trial's finish"
    assert slow_done.wait(3.0), "the finish never ran"
    deadline = time.monotonic() + 2.0
    while not any(m["type"] == "trial" for m in emitted) and time.monotonic() < deadline:
        time.sleep(0.01)
    assert any(m["type"] == "trial" for m in emitted), "the trial's message did not come from the finish thread"


def test_after_the_shutdown_closes_the_finishers_a_trial_ending_is_finished_on_the_holds_own_thread(monkeypatch):
    """Round 9 nit 7: the shutdown closes the finish list and joins what it holds; a hold after that finishes its trial on its own thread (no
    thread can start after the join), while a hold before it starts a tracked finish thread."""
    ran_on: list = []
    monkeypatch.setattr(realmodes, "finish_trial", lambda *a: ran_on.append(threading.current_thread()))
    runner = runner_stub(lock=threading.RLock(), since=lambda mark: {"overruns": 0, "ticks": 1}, mark=lambda: 0)
    live: Any = real_live(None, lambda m: None)
    live.session = session_stub(
        host=SimpleNamespace(ticks=(), mode=None, setpoint=None, t=1.0, trim=None),
        runner=runner,
        mode="trial",
    )
    live.spec = SimpleNamespace(kind="real")

    def trial_ends():
        live.trials.trial = Trial("balance", "S1", 0.25, 0.0, 10.0)
        live.trials.mark = 0
        reallive.RealLive.hold(cast(Any, live), why="stopped by the page")

    trial_ends()
    assert len(live.finish_threads) == 1, "before the shutdown the finish is a tracked thread of its own"
    live.finish_threads[0].join(3)
    assert ran_on and ran_on[0] is not threading.current_thread(), "the finish ran on the hold's thread"
    closed = realmodes.close_finishers(live)
    assert len(closed) == 1, "the close did not hand back the finish it must join"
    trial_ends()
    assert ran_on[-1] is threading.current_thread(), (
        "after the close a finish was started on a new thread (after the join)"
    )
    assert len(live.finish_threads) == 1, "a finish thread was tracked after the list was closed"
