"""The session's swap and the port claim (host/served/reallive.py `swap`, host/link/relink.py): a relink's halt check and its adoption are one
step against a demote or a shutdown that swaps the session and lets the port go. So a session that holds the port is never left unmarked, and
the port is let go even when the session's close raises. Events, not sleeps: each interleaving is forced by the test, and a bounded wait
(WAIT) that never comes is a failure. Pure: the ports, the open and the session are fakes; the calibration, the marker and the note are real."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any, cast

import pytest

from core import owner
from host import machsel
from host.cal import calib
from host.cal.calstore import CalStore
from host.link import relink as relink_mod
from host.served.reallive import RealLive
from host.served.realsession import Session

GOOD = {"version": 1, "legmap": [2, 1, 3, 4, 5, 6], "sign": [1, -1, 1, -1, 1, -1], "turns": [0, 1, -2, 0, 0, 3],
        "zero": [0.01, -0.02, 0.0, 0.003, 0.0, -0.1], "current_ma": [1000] * 6, "meta": {"by": "test"}}
REAL = machsel.MachineSpec("real", "/dev/cu.usbmodem9", "D6B0C1")
WAIT = 10.0  # s: a bound on waiting for an event, never a pause; an event that does not come is a failure


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    calib.save(calib.validate(GOOD), tmp_path / "cal.json")  # rev 1: the file the claim's marker sits beside
    monkeypatch.setattr(relink_mod, "BACKOFF", (0.01, 0.02))
    monkeypatch.setattr(relink_mod.machsel, "resolve", lambda spec, ports=None: REAL)
    monkeypatch.setattr(RealLive, "hold", lambda self, why=None, keep_label=False: None)  # (the fake session has no runner)


class Fake:
    """A session stand-in: its close appends to `log`, and raises when asked."""

    def __init__(self, log: list, close_raises: bool = False):
        self.log, self.close_raises, self.closed = log, close_raises, False
        self.machine = SimpleNamespace()

    def close(self, stop: bool = True) -> None:
        self.closed = True
        self.log.append("closed")
        if self.close_raises:
            raise RuntimeError("close failed")


def make_live() -> RealLive:
    absent = Session.absent("no USB device with serial 'D6B0C1' is plugged in")
    return RealLive(cast(Any, absent), machsel.parse("real:sn:D6B0C1"), {}, lambda m: None, None, 1.0)


def port_is_unmarked() -> bool:
    return not CalStore().held_path().exists() and owner.read() is None


def test_a_demote_during_an_adoption_waits_for_it_and_closes_the_adopted_session(monkeypatch):
    """The race that defeated the guard: the relink has passed its halt check and is adopting when a demote arrives. The demote halts the relink
    first, then waits for the adoption (it holds the swap lock), then swaps the session and lets the claim go: the adopted session is closed,
    and the port is unmarked. Whatever the interleaving, no session stays connected without its marker and note."""
    log: list = []
    fresh = Fake(log)
    entered, proceed, halted = threading.Event(), threading.Event(), threading.Event()
    monkeypatch.setattr(Session, "opened", classmethod(lambda cls, spec, opening: fresh))
    real_adopt = RealLive.adopt

    def paused_adopt(self, session, spec, token=None):
        entered.set()
        assert proceed.wait(WAIT)
        real_adopt(self, session, spec, token)
        log.append("adopted")

    real_request_stop = relink_mod.Relink.request_stop

    def request_stop(self):
        real_request_stop(self)
        halted.set()

    monkeypatch.setattr(RealLive, "adopt", paused_adopt)
    monkeypatch.setattr(relink_mod.Relink, "request_stop", request_stop)
    live = make_live()
    relink = relink_mod.Relink(live, live.spec, first=0.0)
    live.companions = [relink]
    relink.start()
    assert entered.wait(WAIT)  # the relink holds the swap lock, past its halt check, inside the adoption
    demote = threading.Thread(target=live.demote, args=("the cable is pulled",))
    demote.start()
    assert halted.wait(WAIT)  # the demote has halted the relink, and now waits on the swap lock
    proceed.set()
    demote.join(WAIT)
    relink._thread.join(WAIT)
    assert not demote.is_alive() and not relink._thread.is_alive()
    assert log == ["adopted", "closed"]  # the demote closed what the adoption installed, after it
    assert live.absent and fresh.closed
    assert port_is_unmarked()


def test_a_stop_during_the_claim_opens_nothing_and_the_claim_goes(monkeypatch):
    live = make_live()
    relink = relink_mod.Relink(live, live.spec, first=0.0)
    opened: list = []
    monkeypatch.setattr(Session, "opened", classmethod(lambda cls, spec, opening: opened.append(spec)))
    real_claim = CalStore.claim_serial

    def claim_then_halt(self, device, label):
        token = real_claim(self, device, label)
        relink.request_stop()  # stop() arrives during the claim
        return token

    monkeypatch.setattr(CalStore, "claim_serial", claim_then_halt)
    relink._run()  # synchronous: the try runs here, and returns at its halt check
    assert opened == []  # nothing was opened
    assert live.absent and port_is_unmarked()


def test_a_stop_during_the_open_closes_the_session_and_lets_the_port_go(monkeypatch):
    log: list = []
    live = make_live()
    relink = relink_mod.Relink(live, live.spec, first=0.0)
    fresh = Fake(log)

    def open_then_halt(cls, spec, opening):
        relink.request_stop()  # stop() arrives during the open: the session it returns is closed, not adopted
        return fresh

    monkeypatch.setattr(Session, "opened", classmethod(open_then_halt))
    relink._run()
    assert log == ["closed"] and live.absent and live.session is not fresh
    assert port_is_unmarked()


def test_a_shutdown_whose_close_raises_still_lets_the_port_go():
    log: list = []
    live = make_live()
    live.session = cast(Any, Fake(log, close_raises=True))  # a connected session, holding the port
    live.serial_token = CalStore().claim_serial("/dev/cu.usbmodem9", "host.server real:D6B0C1")
    with pytest.raises(RuntimeError, match="close failed"):
        live._shutdown()
    assert log == ["closed"] and live.serial_token is None
    assert port_is_unmarked()


def test_a_demote_whose_close_raises_still_lets_the_port_go():
    log: list = []
    live = make_live()
    live.session = cast(Any, Fake(log, close_raises=True))
    live.serial_token = CalStore().claim_serial("/dev/cu.usbmodem9", "host.server real:D6B0C1")
    with pytest.raises(RuntimeError, match="close failed"):
        live.demote("the cable is pulled")
    assert log == ["closed"] and live.absent and live.serial_token is None
    assert port_is_unmarked()
