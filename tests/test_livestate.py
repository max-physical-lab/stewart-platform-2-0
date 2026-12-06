"""Unit tests for lifecycle-grouped RealLive state holders (host/served/livestate.py)."""

from __future__ import annotations

import threading
from typing import Any, cast

from host.cal.calstore import CalStore, Conflict
from host.served.livestate import PortClaimState, RecordingState, TrialState
from host.served.reallive import RealLive
from host.served.realsession import Session
from host.session import machsel


def test_port_claim_state_queues_refused_release_and_retries_once(monkeypatch):
    """A store Conflict keeps the token in pending_release; retry_pending drains and releases it cleanly."""
    state = PortClaimState(release_wait=0.01)
    attempts: list[str] = []

    def flaky_release(self, token: str) -> None:
        attempts.append(token)
        if len(attempts) == 1:
            raise Conflict("busy", "lock")

    monkeypatch.setattr(CalStore, "release_serial", flaky_release)
    state.serial_token = "tok-1"
    state.let_go()
    assert state.serial_token is None
    assert state.pending_release == ["tok-1"]
    state.retry_pending()
    assert state.pending_release == []
    assert attempts == ["tok-1", "tok-1"]


def test_port_claim_state_retry_is_single_flight():
    """Concurrent retry_pending calls never attempt the same token twice."""
    state = PortClaimState()
    state.pending_release.append("tok-a")
    entered, release = threading.Event(), threading.Event()
    calls: list[str] = []

    def slow_release(token: str) -> None:
        calls.append(token)
        entered.set()
        assert release.wait(5.0)

    t1 = threading.Thread(target=state.retry_pending, args=(slow_release,))
    t2 = threading.Thread(target=state.retry_pending, args=(slow_release,))
    t1.start()
    assert entered.wait(5.0)
    t2.start()
    release.set()
    t1.join(5.0)
    t2.join(5.0)
    assert not t1.is_alive() and not t2.is_alive()
    assert calls == ["tok-a"]
    assert state.pending_release == []


def test_reallive_exposes_grouped_state_with_compatible_properties():
    """RealLive delegates port, trial, and recording state to PortClaimState, TrialState, and RecordingState."""
    absent = Session.absent("none")
    live = RealLive(cast(Any, absent), machsel.parse("emu"), {}, lambda _m: None, None, 1.0)
    assert isinstance(live.port, PortClaimState)
    assert isinstance(live.trials, TrialState)
    assert isinstance(live.recs, RecordingState)

    live.serial_token = "t1"
    assert live.port.serial_token == "t1"
    live.trial_sig = "sig-x"
    assert live.trials.sig == "sig-x"
    live.saving.add("run-1")
    assert "run-1" in live.recs.saving
    assert live.finish_threads == ()
