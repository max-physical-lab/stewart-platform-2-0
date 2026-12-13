"""Unit tests for lifecycle-grouped RealLive state holders (host/served/livestate.py)."""

from __future__ import annotations

import threading
from typing import Any, cast

import pytest

from host.cal.calstore import CalStore, Conflict
from host.served import realmodes
from host.served.livestate import PortClaimState, RecordingState, TrialState
from host.served.reallive import RealLive
from host.served.realsession import Session
from host.session import machsel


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

    monkeypatch.setattr(CalStore, "release_serial", flaky_release)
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
    live = RealLive(cast(Any, absent), machsel.parse("emu"), {}, lambda _m: None, None, 1.0)
    assert isinstance(live.port, PortClaimState)
    assert isinstance(live.trials, TrialState)
    assert isinstance(live.recs, RecordingState)

    live.port.serial_token = "t1"
    assert live.port.serial_token == "t1"
    live.trials.sig = "sig-x"
    assert live.trials.sig == "sig-x"
    live.recs.saving.add("run-1")
    assert "run-1" in live.recs.saving
    assert live.finish_threads == ()


def test_realmodes_finisher_lifecycle_on_reallive():
    """start_finisher / close_finishers work on RealLive (grouped TrialState)."""
    absent = Session.absent("none")
    live = RealLive(cast(Any, absent), machsel.parse("emu"), {}, lambda _m: None, None, 1.0)
    done, ran_inline = threading.Event(), []
    realmodes.start_finisher(live, done.set)
    assert done.wait(5.0)
    threads = realmodes.close_finishers(live)
    assert len(threads) == 1
    realmodes.join_finishers(threads)
    realmodes.start_finisher(live, lambda ran=ran_inline: ran.append(threading.current_thread().ident))
    assert ran_inline == [threading.current_thread().ident]


@pytest.mark.parametrize(
    "name",
    [
        "serial_token",
        "pending_release",
        "pending_stop",
        "trial",
        "meter",
        "trial_sig",
        "trial_mark",
        "hold_tap",
        "recording",
        "saving",
        "savers",
        "session_rec",
    ],
)
def test_the_state_groups_are_the_only_way_to_a_lifecycle_field(name):
    """One owner per field (#844): a lifecycle field is read as `live.port|trials|recs.<field>`, never through a flat alias on RealLive."""
    assert not hasattr(RealLive, name)
