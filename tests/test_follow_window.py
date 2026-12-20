"""Round 6 block 2: calrun.vision.follow on, admitted before a Stop and run after it, must not leave Follow on. The check and the turning on
checked and written through StopAdmission.commit; a Stop admitted during the on is admitted at once and its check rolls the on back. Ported from the reviewer's probe (removed), with the Stop's admission blocking as the real command() does."""

from __future__ import annotations

import threading
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any

import pytest

from host.camera import visioncal, visiontrim
from host.served.stopadmission import TrimFreeze
from tests.livestub import double_live, live_stub, session_stub, stops_for
from host.calrun import calhandlers


class _Live:
    def __init__(self, epoch: int | None):
        self.epoch, self.crank = epoch, None
        self.stops = stops_for(self)  # the admission (reallive: RealLive.stops)
        self.session = session_stub(host=SimpleNamespace(cal=None, trim_frozen=False), calib=SimpleNamespace(rev=None))
        self.vision = _VisionCal(self)

    @property
    def stop_epoch(self) -> int:
        return self.stops.epoch

    @stop_epoch.setter
    def stop_epoch(self, v: int) -> None:
        self.stops.epoch = v

    def admitted_epoch(
        self,
    ) -> int:  # (the camera thread runs no command: the current count, as reallive.admitted_epoch)
        return self.stops.admitted_epoch(self.epoch)

    def check_stop(self, epoch) -> None:
        self.stops.check(epoch)


class _VisionCal:
    """The real set_follow's shape (host/camera/visioncal.py): Follow on starts Live, then the follow's on (issuer recorded)."""

    def __init__(self, live: _Live):
        self.live, self.follow = live, visiontrim.VisionTrim(live)
        self.during_on: Callable[[], None] | None = None

    def set_follow(self, on: bool, who=None, client=None) -> None:
        if on:
            if self.during_on is not None:
                self.during_on()  # a Stop admitted here waits for the admission lock
        self.follow.set_on(on, who, client)


def _stop_admission(live: _Live) -> threading.Thread:
    """A Stop's admission on its own thread: its epoch bump and the Follow close, under the admission lock (as command() does)."""

    def admit():
        with live.stops.lock:
            live.stop_epoch += 1
            TrimFreeze(SimpleNamespace(vision=live.vision, session=live.session)).close_and_freeze()

    t = threading.Thread(target=admit, daemon=True)
    t.start()
    return t


@pytest.fixture
def _answers(monkeypatch):
    monkeypatch.setattr(calhandlers.calreads, "answer", lambda *a, **k: None)
    monkeypatch.setattr(calhandlers, "issuer", lambda live, page: (None, "page #1"))
    monkeypatch.setattr(visioncal, "verb", lambda live, msg: {})


def test_follow_on_admitted_before_a_stop_and_run_after_it_is_off_after_the_stop(_answers):
    """Follow's on is one critical section under the admission lock with its check: a Stop admitted during it waits, then closes Follow. The
    command completes (no rollback); Follow is off after the Stop, and the Stop is counted."""
    live = _Live(epoch=0)
    threads: list[threading.Thread] = []
    live.vision.during_on = lambda: threads.append(_stop_admission(live))  # the Stop lands while the on runs
    calhandlers.vision_follow(live, 1, {"on": True})
    for t in threads:
        t.join(2.0)
    assert live.stop_epoch == 1
    assert live.vision.follow.on is False, (
        "Follow is on after the Stop was answered: the Stop's close did not follow the on"
    )


def test_follow_on_admitted_after_a_stop_is_refused_and_leaves_follow_off(_answers):
    live = _Live(epoch=0)
    live.stop_epoch = 1  # the Stop came first (the command was admitted before it)
    with pytest.raises(ValueError, match="Stop came"):
        calhandlers.vision_follow(live, 1, {"on": True})
    assert live.vision.follow.on is False


def test_turning_follow_off_is_never_refused_by_a_stop(_answers):
    live = _Live(epoch=0)
    live.stop_epoch = 1
    calhandlers.vision_follow(live, 1, {"on": False})  # must not raise
    assert live.vision.follow.on is False


def test_a_batch_begun_before_a_stop_writes_no_zero_even_when_it_completes_after_it(monkeypatch):
    """Round 6 block 3: a camera batch whose first row was accepted before a Stop is voided by it, whatever epoch the camera thread reads
    when the batch completes: the epoch is the one taken with the first row (consume), and caltrim.trim checks it under the runner's lock."""
    from host.camera import visiontrim as vt_mod

    live = _Live(epoch=None)  # the camera thread
    live.session.host = SimpleNamespace(cal=None, trim_frozen=False)
    vt = vt_mod.VisionTrim(live, clock=lambda: 0.0)
    vt.set_on(True)
    row = {"t_exp": 1000.0, "ok": True, "trusted": True, "e_deg": [3.0, 0.0, 0.0, 0.0, 0.0, 0.0]}
    for _ in range(vt_mod.N - 1):
        vt.consume(row, source=live.session)  # the batch's first row is taken at stop count 0
    live.stop_epoch = 1  # a Stop lands (Follow still on in this interleaving: the close is after it, in this model)
    vt.consume(
        row, source=live.session
    )  # the batch completes: its estimate's increment is refused under the lock, and the estimate is dropped and counted (round 7 P7)
    assert live.session.host.cal is None, "a zero was written from rows a Stop voided"
    assert vt.events == type(vt.events)(), "the voided estimate is not recorded as applied"
    assert vt.counts["voided"] == 1, "the voided estimate was not counted"


def test_a_stop_admitted_through_command_freezes_the_trim_and_closes_follow(monkeypatch):
    """Gap B: RealLive.command on a Stop calls the Stop's freeze and Follow close (the admission path, not a direct call), and bumps the
    epoch after them. A mutant that drops the call leaves the trim moving on a held machine."""
    import threading as _t

    from host.served import realcmd, reallive

    monkeypatch.setattr(realcmd, "admit", lambda live, msg, page: True)
    monkeypatch.setattr(reallive.verbs, "stop_now_keys", lambda: frozenset({"stop-key"}))
    seen: dict = {}
    live: Any = double_live(lambda msg: None)
    live.policy = SimpleNamespace(key=lambda m: "stop-key", drives=frozenset())
    live.stops.admitted, live.stops.epoch, live.stops.lock = {}, 0, _t.Lock()
    live.inbox = SimpleNamespace(put=lambda page, msg: [])
    live.stops.queue = SimpleNamespace(submit=lambda *a: None)
    live.session = session_stub(host=SimpleNamespace(trim_frozen=False))
    live.vision = SimpleNamespace(set_follow=lambda on, *a: seen.setdefault("follow", on))
    live.command({"type": "power", "action": "stop"}, page=1)
    assert live.session.host.trim_frozen is True, "a Stop through command() did not freeze the trim"
    assert seen.get("follow") is False, "a Stop through command() did not close Follow"
    assert live.stops.epoch == 1


def test_a_stop_between_two_legs_keeps_the_leg_already_applied_in_the_ledger(monkeypatch):
    """Round 9 nit 6: an estimate whose first leg went in before a Stop voids the rest: the applied leg counts as applied and is an event (the
    ledger matches the zeros), and only the legs not applied are voided."""
    calls: list[int] = []

    def fake_trim(live, leg, deg, origin=None, epoch=None, *, source=None):
        calls.append(leg)
        if len(calls) == 2:  # a Stop lands before the second leg's check (caltrim.trim's own check raises)
            raise ValueError("not run: a Stop came since")

    monkeypatch.setattr(visiontrim.caltrim, "trim", fake_trim)
    live = live_stub(admitted_epoch=lambda: 0, session=session_stub())
    vt = visiontrim.VisionTrim(live, clock=lambda: 0.0)
    vt.set_on(True)
    row = {
        "t_exp": 1e9,
        "ok": True,
        "trusted": True,
        "e_deg": [0.5, 0.5, 0, 0, 0, 0],
    }  # two legs well outside their deadband: both are fixed
    for _ in range(visiontrim.N):  # the stream's rows: the N-th completes the batch and its estimate
        vt.consume(row, source=live.session)
    assert calls == [0, 1], "the estimate's legs were not both tried"
    assert vt.counts["applied"] == 1, "the leg applied before the Stop is not in the ledger"
    assert [e["legs"] for e in vt.events] == [[0]], "the events do not match the zeros that moved"
    assert vt.counts["voided"] == 1, "only the leg not applied is voided"


def test_the_fake_trim_takes_the_real_trims_arguments():
    """Test-double ratchet (#205): a fake trim must accept every argument the caller passes to the real caltrim.trim (visiontrim passes epoch=)."""
    import inspect

    from host.camera import visiontrim

    sig = inspect.signature(visiontrim.caltrim.trim)
    sig.bind(
        None, 0, 1.0, origin=None, epoch=None, source=None
    )  # raises TypeError when the real signature drops one of them
