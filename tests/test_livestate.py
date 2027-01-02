"""Unit tests for lifecycle-grouped RealLive state holders (host/served/livestate.py)."""

from __future__ import annotations

import threading
import time
from typing import Any, cast

import pytest

from host.cal.calstore import Conflict
from host.cal.heldmarker import PortClaim
from host.served.livestate import PortClaimState, RecordingState, TrialState
from hwc.serve.machine.lastwrites import LastWrites
from host.served.reallive import RealLive
from host.served.realsession import Session
from host.session import machsel
from tests.livestub import LeaseStub


class _SignalLock:
    """Lock that signals `entered` when thread `who` reaches acquire(), so contention is deterministic."""

    def __init__(self, entered: threading.Event, who: str) -> None:
        self._lock, self._entered, self._who = threading.Lock(), entered, who

    def __enter__(self) -> _SignalLock:
        if threading.current_thread().name == self._who:
            self._entered.set()
        self._lock.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self._lock.release()


def test_port_claim_state_queues_refused_release_and_retries_once(monkeypatch):
    """Store Conflict or OSError keeps tokens in pending_release; retry_pending drains and releases them cleanly."""
    state = PortClaimState(release_wait=0.01)
    attempts: list[str] = []

    def flaky_release(self, token: str) -> None:
        attempts.append(token)
        if len(attempts) == 1:
            raise Conflict("busy", "lock")
        if len(attempts) == 2:
            raise OSError("transient io")

    monkeypatch.setattr(PortClaim, "release", flaky_release)
    state.serial_token = "tok-1"
    state.let_go()
    assert state.serial_token is None
    assert state.pending_release == ["tok-1"]
    state.retry_pending()
    assert state.pending_release == ["tok-1"]
    state.retry_pending()
    assert state.pending_release == []
    assert attempts == ["tok-1", "tok-1", "tok-1"]


def test_port_claim_state_retry_is_single_flight():
    """Concurrent retry_pending calls contend on retry_lock and never attempt the same token twice."""
    state = PortClaimState()
    state.pending_release.append("tok-a")
    entered, waiter_at_lock, release = threading.Event(), threading.Event(), threading.Event()
    state.retry_lock = cast(Any, _SignalLock(waiter_at_lock, "retry-2"))
    calls: list[str] = []

    def slow_release(token: str) -> None:
        calls.append(token)
        entered.set()
        assert release.wait(5.0)

    t1 = threading.Thread(target=state.retry_pending, args=(slow_release,), name="retry-1")
    t2 = threading.Thread(target=state.retry_pending, args=(slow_release,), name="retry-2")
    t1.start()
    assert entered.wait(5.0)
    t2.start()
    assert waiter_at_lock.wait(5.0)
    release.set()
    t1.join(5.0)
    t2.join(5.0)
    assert not t1.is_alive() and not t2.is_alive()
    assert calls == ["tok-a"]
    assert state.pending_release == []


def test_port_claim_state_retry_requeues_unattempted_tokens_on_error():
    """An unexpected exception mid-batch re-queues remaining unattempted tokens instead of dropping them."""
    state = PortClaimState()
    state.pending_release.extend(["tok-1", "tok-2", "tok-3"])
    seen: list[str] = []

    def boom_first(token: str) -> None:
        seen.append(token)
        if token == "tok-1":
            raise RuntimeError("boom")

    with pytest.raises(RuntimeError, match="boom"):
        state.retry_pending(boom_first)
    assert seen == ["tok-1"]
    assert state.pending_release == ["tok-2", "tok-3"]


def test_reallive_exposes_grouped_state_with_compatible_properties():
    """RealLive delegates port, trial, and recording state to PortClaimState, TrialState, and RecordingState."""
    absent = Session.absent("none")
    live = RealLive(cast(Any, absent), machsel.parse("emu"), {}, lambda _m: None, LeaseStub(), 1.0)
    assert isinstance(live.port, PortClaimState)
    assert isinstance(live.trials, TrialState)
    assert isinstance(live.recs, RecordingState)

    live.port.serial_token = "t1"
    assert live.port.serial_token == "t1"
    live.trials.mark = 7
    assert live.trials.mark == 7
    live.recs.saving.add("run-1")
    assert "run-1" in live.recs.saving


def test_the_shutdown_waits_for_the_writes_still_running_and_starts_no_thread_after():
    """A trial's evidence and a recording are not a daemon's to lose: a deploy restarts the hub."""
    absent = Session.absent("none")
    live = RealLive(cast(Any, absent), machsel.parse("emu"), {}, lambda _m: None, LeaseStub(), 1.0)
    wrote: list = []
    for writes in (live.trials.finishes, live.recs.saves):
        writes.run(lambda which=writes: (time.sleep(0.3), wrote.append(which)))
    live.shutdown()
    assert set(wrote) == {live.trials.finishes, live.recs.saves}
    for writes in (live.trials.finishes, live.recs.saves):
        writes.run(lambda: wrote.append(threading.current_thread()))
        assert wrote[-1] is threading.current_thread()


def test_a_write_that_never_ends_holds_the_shutdown_no_longer_than_its_bound():
    writes, stuck = LastWrites("w"), threading.Event()
    writes.run(lambda: stuck.wait(30.0) or pytest.fail("the shutdown waited for it"))
    writes.close(0.05)
    stuck.set()


def test_writes_that_begin_at_once_are_all_waited_for_and_one_that_cannot_is_none_to_wait_for(monkeypatch):
    """#1992: two holds rebuilt the list of threads at once and one of them was gone from it; a thread listed before it was started, which then could not
    be, failed the wait for the others."""
    writes, wrote, other = LastWrites("w"), [], []
    writes.run(lambda: wrote.append(1))
    alive = threading.Thread.is_alive

    def another_begins(self):  # (as the second is about to be listed)
        if not other:
            other.append(threading.Thread(target=writes.run, args=(lambda: (time.sleep(0.5), wrote.append(3)),)))
            other[0].start()
            other[0].join(0.3)
        return alive(self)

    with monkeypatch.context() as m:
        m.setattr(threading.Thread, "is_alive", another_begins)
        writes.run(lambda: wrote.append(2))
    other[0].join(5.0)
    with monkeypatch.context() as m:
        m.setattr(threading.Thread, "start", lambda self: (_ for _ in ()).throw(RuntimeError("can't start new thread")))
        with pytest.raises(RuntimeError, match="can't start"):
            writes.run(lambda: wrote.append(4))
    writes.close(5.0)
    assert sorted(wrote) == [1, 2, 3]
