"""Round 6 block 2: calrun.vision.follow on, admitted before a Stop and run after it, must not leave Follow on. The check and the turning on
run under the admission lock (RealLive.admission_guard); a Stop's admission takes that lock too, so it waits for the on and then closes
it. Ported from the reviewer's probe probe_rr5_follow_window.py, with the Stop's admission blocking as the real command() does."""

from __future__ import annotations

import threading
from collections.abc import Callable
from types import SimpleNamespace
from typing import Any, cast

import pytest

from host.camera import visioncal, visiontrim
from tests.livestub import real_live
from host.calrun import calhandlers
from host.served.reallive import RealLive
from host.served.realstopgate import StopGate


class _Live:
    def __init__(self, epoch: int | None):
        self.epoch, self.stop_epoch, self.crank = epoch, 0, None
        self._stops = threading.Lock()  # the admission lock (reallive: _stops)
        self.session = SimpleNamespace(runner=SimpleNamespace(lock=threading.Lock()), host=SimpleNamespace(cal=None, trim_frozen=False),
                                       calib=SimpleNamespace(rev=None))
        self.vision = _VisionCal(self)
        self.follow_on = StopGate.follow_on.__get__(self)  # (the real refusal: a Follow on while the trim is frozen)

    def admitted_epoch(self) -> int:  # (the camera thread runs no command: the current count, as reallive.admitted_epoch)
        return self.stop_epoch if self.epoch is None else self.epoch

    def check_stop(self, epoch) -> None:
        if epoch is not None and epoch != self.stop_epoch:
            raise ValueError("not run: a Stop came since")

    def admission_guard(self, epoch, fn):
        return RealLive.admission_guard(cast(Any, self), epoch, fn)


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
        with live._stops:
            live.stop_epoch += 1
            RealLive._stop_everything_trim(cast(Any, SimpleNamespace(vision=live.vision, session=live.session)))

    t = threading.Thread(target=admit, daemon=True)
    t.start()
    return t


@pytest.fixture
def _answers(monkeypatch):
    monkeypatch.setattr(calhandlers.calreads, "answer", lambda *a, **k: None)
    monkeypatch.setattr(calhandlers, "issuer", lambda live, page: (None, "page #1"))
    monkeypatch.setattr(visioncal, "verb", lambda live, msg: {})


def test_follow_on_admitted_before_a_stop_and_run_after_it_is_off_after_the_stop(_answers):
    live = _Live(epoch=0)
    threads: list[threading.Thread] = []
    live.vision.during_on = lambda: threads.append(_stop_admission(live))  # the Stop lands after the check, before the on
    calhandlers.vision_follow(live, 1, {"on": True})
    for t in threads:
        t.join(2.0)
    assert live.stop_epoch == 1
    assert live.vision.follow.on is False, "Follow is on after the Stop was answered: the on ran after the Stop's close"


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
        vt.consume(row)  # the batch's first row is taken at stop count 0
    live.stop_epoch = 1  # a Stop lands (Follow still on in this interleaving: the close is after it, in this model)
    vt.consume(row)  # the batch completes: its estimate's increment is refused under the lock, and the estimate is dropped and counted (round 7 P7)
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
    live: Any = real_live(None, lambda msg: None)
    live.policy = SimpleNamespace(key=lambda m: "stop-key")
    live._admitted, live._stopped_here, live._stop_epoch, live._stops = {}, set(), 0, _t.Lock()
    live.inbox = SimpleNamespace(put=lambda page, msg: [])
    live._stop_queue = SimpleNamespace(submit=lambda *a: None)
    live._wake, live._out = _t.Event(), lambda m: None
    live.session = SimpleNamespace(host=SimpleNamespace(trim_frozen=False))
    live.vision = SimpleNamespace(set_follow=lambda on, *a: seen.setdefault("follow", on))
    live.command({"type": "power", "action": "stop"}, page=1)
    assert live.session.host.trim_frozen is True, "a Stop through command() did not freeze the trim"
    assert seen.get("follow") is False, "a Stop through command() did not close Follow"
    assert live._stop_epoch == 1


def test_a_stop_between_two_legs_keeps_the_leg_already_applied_in_the_ledger(monkeypatch):
    """Round 9 nit 6: an estimate whose first leg went in before a Stop voids the rest: the applied leg counts as applied and is an event (the
    ledger matches the zeros), and only the legs not applied are voided."""
    import numpy as np

    calls: list[int] = []

    def fake_trim(live, leg, deg, origin=None, check=None):
        calls.append(leg)
        if len(calls) == 2:  # a Stop lands before the second leg's check (caltrim.trim's own check raises)
            raise ValueError("not run: a Stop came since")

    monkeypatch.setattr(visiontrim.caltrim, "trim", fake_trim)
    live = SimpleNamespace(admitted_epoch=lambda: 0, check_stop=lambda epoch: None)
    vt = visiontrim.VisionTrim(live, clock=lambda: 0.0)
    vt.on = True
    rows = np.array([[0.5, 0.5, 0, 0, 0, 0]] * visiontrim.N, float)  # two legs well outside their deadband: both are fixed
    vt._estimate(rows, 0)
    assert calls == [0, 1], "the estimate's legs were not both tried"
    assert vt.counts["applied"] == 1, "the leg applied before the Stop is not in the ledger"
    assert [e["legs"] for e in vt.events] == [[0]], "the events do not match the zeros that moved"
    assert vt.counts["voided"] == 1, "only the leg not applied is voided"
