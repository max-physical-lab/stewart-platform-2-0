"""The session's swap and the port claim (host/served/reallive.py `swap`, host/served/relink.py): a relink's halt check and its adoption are one
step against a demote or a shutdown that swaps the session and lets the port go; a demote's new relink is made and halted under the same lock;
the port is let go even when the session's close raises, and a release that cannot take the store lock stays pending instead of raising.
Events, not sleeps: each interleaving is forced by the test, and a bounded wait (WAIT) that never comes is a failure. Pure: the ports, the open
and the session are fakes; the calibration, the marker and the note are real."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any, cast

import pytest

from host.cal.calstore import CalStore, Conflict
from host.cal.heldmarker import PortClaim
from host.served import relink as relink_mod
from host.served.reallive import RealLive
from host.served.realsession import Session

from tests.relink_box import Fake, isolate, make_live, port_is_unmarked

WAIT = 10.0  # s: a bound on waiting for an event, never a pause; an event that does not come is a failure
DEMOTE = "demote-under-test"


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    isolate(tmp_path, monkeypatch)


class SignalLock:
    """A lock that, when the thread named `who` asks for it, sets `reached` before it waits: the test knows the demote is at the lock."""

    def __init__(self, reached: threading.Event, who: str):
        self._lock, self._reached, self._who = threading.Lock(), reached, who

    def acquire(self, blocking: bool = True, timeout: float = -1) -> bool:
        if threading.current_thread().name == self._who:
            self._reached.set()
        return self._lock.acquire(blocking, timeout)

    def release(self) -> None:
        self._lock.release()

    def __enter__(self) -> SignalLock:
        self.acquire()
        return self

    def __exit__(self, *exc: object) -> None:
        self.release()


def test_a_demote_during_an_adoption_waits_for_it_and_closes_the_adopted_session(monkeypatch):
    """The race that defeated the guard: the relink has passed its halt check and is adopting when a demote arrives. The demote halts the relink,
    then reaches the swap lock (the test sees it arrive, not a sleep), and waits there; the adoption completes; the demote swaps the session and
    lets the claim go: the adopted session is closed, and the port is unmarked. Whatever the interleaving, no session stays connected without
    its marker and note."""
    log: list = []
    fresh = Fake(log)
    entered, proceed, halted, reached = threading.Event(), threading.Event(), threading.Event(), threading.Event()
    monkeypatch.setattr(Session, "opened", classmethod(lambda cls, spec, opening, twin=None: fresh))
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
    live.swap = cast(
        Any, SignalLock(reached, DEMOTE)
    )  # (the relink's own acquires do not signal: only the demote thread's)
    relink = relink_mod.Relink(live, live.spec, first=0.0)
    live.companions = [relink]
    relink.start()
    assert entered.wait(WAIT)  # the relink holds the swap lock, past its halt check, inside the adoption
    demote = threading.Thread(target=live.demote, args=("the cable is pulled",), name=DEMOTE)
    demote.start()
    assert halted.wait(WAIT) and reached.wait(WAIT)  # the demote has halted the relink, and is at the swap lock
    proceed.set()
    demote.join(WAIT)
    relink.join(WAIT)
    assert not demote.is_alive() and not relink.is_alive()
    assert log == ["adopted", "closed"]  # the demote closed what the adoption installed, after it
    assert live.absent and fresh.closed
    assert port_is_unmarked()


def test_a_shutdown_during_a_demote_halts_the_relink_the_demote_makes(monkeypatch):
    """A demote makes its relink under the swap lock; a shutdown that starts meanwhile cannot take the lock until the demote has finished,
    and then halts every relink it finds, the demote's included. Nothing is adopted, no marker remains, and the relink never runs. The shutdown
    runs on its own thread, started from the constructor: joining it there would wait on the swap lock that the demote holds, so the join comes
    after the demote returns."""
    live = make_live()
    live.thread = cast(Any, SimpleNamespace(is_alive=lambda: True))  # the frames run: the demote would start its relink
    live.port.serial_token = CalStore().port.claim("/dev/cu.usbmodem9", "host.server real:D6B0C1")
    opened: list = []
    monkeypatch.setattr(Session, "opened", classmethod(lambda cls, spec, opening, twin=None: opened.append(spec)))
    real_relink = relink_mod.Relink
    made: list = []
    started: list = []
    shutdowns: list = []

    class Traced(real_relink):
        """A real Relink: its start is recorded (not run), and its constructor starts the shutdown. A subclass, not a function, so the
        isinstance check in _shutdown still holds on the name the test replaces."""

        def __init__(self, live_, spec, first=None):
            super().__init__(live_, spec, first)
            self.start = lambda: started.append(self)  # (recorded, not run: a try that ran now would race the shutdown)
            made.append(self)
            t = threading.Thread(target=live.end.shutdown, name="shutdown-under-test", daemon=True)
            t.start()  # (not joined here: the demote holds the swap lock this needs)
            shutdowns.append(t)

    monkeypatch.setattr(relink_mod, "Relink", Traced)
    live.demote("the cable is pulled")
    assert shutdowns and len(made) == 1
    shutdowns[0].join(WAIT)
    assert not shutdowns[0].is_alive()
    relink = made[0]
    assert started == [relink] and relink.halt.is_set()  # the demote made and started it; the shutdown halted it
    relink.run()  # a halted try is synchronous here: it returns at once, claims nothing and opens nothing
    assert opened == [] and live.absent and port_is_unmarked() and not relink.is_alive()


def test_a_demote_after_the_shutdown_makes_no_relink(monkeypatch):
    live = make_live()
    live.end.shutdown()  # closed
    made: list = []
    real_relink = relink_mod.Relink
    monkeypatch.setattr(relink_mod, "Relink", lambda *a, **k: made.append(a) or real_relink(*a, **k))
    live.demote("the cable is pulled")
    assert made == [] and not [c for c in live.companions if isinstance(c, real_relink)]
    assert live.absent


def test_a_stop_during_the_claim_opens_nothing_and_the_claim_goes(monkeypatch):
    live = make_live()
    relink = relink_mod.Relink(live, live.spec, first=0.0)
    opened: list = []
    monkeypatch.setattr(Session, "opened", classmethod(lambda cls, spec, opening, twin=None: opened.append(spec)))
    real_claim = PortClaim.claim

    def claim_then_halt(self, device, label):
        token = real_claim(self, device, label)
        relink.request_stop()  # stop() arrives during the claim
        return token

    monkeypatch.setattr(PortClaim, "claim", claim_then_halt)
    relink.run()  # synchronous: the try runs here, and returns at its halt check
    assert opened == []  # nothing was opened
    assert live.absent and port_is_unmarked()


def test_a_stop_during_the_open_closes_the_session_and_lets_the_port_go(monkeypatch):
    log: list = []
    live = make_live()
    relink = relink_mod.Relink(live, live.spec, first=0.0)
    fresh = Fake(log)

    def open_then_halt(cls, spec, opening, twin=None):
        relink.request_stop()  # stop() arrives during the open: the session it returns is closed, not adopted
        return fresh

    monkeypatch.setattr(Session, "opened", classmethod(open_then_halt))
    relink.run()
    assert log == ["closed"] and live.absent and live.session is not fresh
    assert port_is_unmarked()


def test_a_shutdown_whose_close_raises_still_lets_the_port_go(caplog):
    """The shutdown says a failed close (stderr) and does not raise: the port's release follows it (host/served/reallive.py `_shutdown`)."""
    log: list = []
    live = make_live()
    live.session = cast(Any, Fake(log, close_raises=True))  # a connected session, holding the port
    live.port.serial_token = CalStore().port.claim("/dev/cu.usbmodem9", "host.server real:D6B0C1")
    live.end.shutdown()
    assert any(
        "closing the session failed: RuntimeError: close failed" in r.getMessage() for r in caplog.records
    )  # (the host's jsonlog record)
    assert log == ["closed"] and live.port.serial_token is None
    assert port_is_unmarked()


def test_a_demote_whose_close_raises_still_lets_the_port_go():
    log: list = []
    live = make_live()
    live.session = cast(Any, Fake(log, close_raises=True))
    live.port.serial_token = CalStore().port.claim("/dev/cu.usbmodem9", "host.server real:D6B0C1")
    with pytest.raises(RuntimeError, match="close failed"):
        live.demote("the cable is pulled")
    assert log == ["closed"] and live.absent and live.port.serial_token is None
    assert port_is_unmarked()


def test_a_release_the_store_cannot_make_stays_pending_and_a_retry_clears_it(monkeypatch):
    """The first release cannot take the calibration store's lock. The demote still starts its relink without raising, the claim is kept
    pending (not lost, not raised), and a retry clears the marker and the note."""
    live = make_live()
    live.thread = cast(Any, SimpleNamespace(is_alive=lambda: True))
    token = CalStore().port.claim("/dev/cu.usbmodem9", "host.server real:D6B0C1")
    live.port.serial_token = token
    real_release = PortClaim.release
    calls: list = []

    def first_refused(self, tok):
        calls.append(tok)
        if len(calls) == 1:
            raise Conflict("calibration busy: the lock stayed taken", "locked")
        return real_release(self, tok)

    monkeypatch.setattr(PortClaim, "release", first_refused)
    live.demote("the cable is pulled", first=3600.0)  # must not raise; the relink's first try is an hour off
    relinks = [c for c in live.companions if isinstance(c, relink_mod.Relink)]
    assert len(relinks) == 1 and relinks[0].is_alive()  # started, and waiting
    assert live.absent and live.port.serial_token is None and live.port.pending_release == [token]
    assert CalStore().port.held_path().exists()  # the marker is still there: the release is pending
    live.retry_pending_release()
    assert live.port.pending_release == [] and port_is_unmarked()
    relinks[0].stop()


def test_two_retries_at_once_release_each_pending_claim_once(monkeypatch):
    """An old relink's retry (still running after its join timed out) can run beside the shutdown's retry. The second waits at the retry lock
    for the first, finds nothing left to release, and raises nothing: each pending claim is released once."""
    live = make_live()
    token = CalStore().port.claim("/dev/cu.usbmodem9", "host.server real:D6B0C1")
    live.port.pending_release.append(token)
    real_release = PortClaim.release
    calls: list = []
    entered, proceed, reached = threading.Event(), threading.Event(), threading.Event()
    errors: list = []

    def gated(self, tok):
        calls.append(tok)
        if len(calls) == 1:  # the first retry is held inside its release
            entered.set()
            assert proceed.wait(WAIT)
        return real_release(self, tok)

    def second() -> None:
        try:
            live.retry_pending_release()
        except BaseException as e:  # (a raise here is the failure this test is for)
            errors.append(e)

    monkeypatch.setattr(PortClaim, "release", gated)
    live.port.retry_lock = cast(
        Any, SignalLock(reached, "retry-second")
    )  # (the second retry signals that it is at the lock)
    first = threading.Thread(target=live.retry_pending_release, name="retry-first")
    first.start()
    assert entered.wait(WAIT)
    b = threading.Thread(target=second, name="retry-second")
    b.start()
    assert reached.wait(WAIT)  # the second retry is at the lock, waiting for the first
    proceed.set()
    first.join(WAIT)
    b.join(WAIT)
    assert not first.is_alive() and not b.is_alive() and errors == []
    assert len(calls) == 1 and live.port.pending_release == [] and port_is_unmarked()
