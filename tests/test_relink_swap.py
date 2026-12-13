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

from core import owner
from host.session import machsel
from host.link import calmodel
from host.cal.calstore import CalStore, Conflict
from host.served import relink as relink_mod
from host.served.reallive import RealLive
from host.served.realsession import Session
from tests.calfixtures import seed_cal
from tests.livestub import session_stub

GOOD = {
    "version": 1,
    "legmap": [2, 1, 3, 4, 5, 6],
    "sign": [1, -1, 1, -1, 1, -1],
    "turns": [0, 1, -2, 0, 0, 3],
    "zero": [0.01, -0.02, 0.0, 0.003, 0.0, -0.1],
    "current_ma": [1000] * 6,
    "meta": {"by": "test"},
}
REAL = machsel.MachineSpec("real", "/dev/cu.usbmodem9", "D6B0C1")
WAIT = 10.0  # s: a bound on waiting for an event, never a pause; an event that does not come is a failure
DEMOTE = "demote-under-test"


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    seed_cal(calmodel.validate(GOOD), tmp_path / "cal.json")  # rev 1: the file the claim's marker sits beside
    monkeypatch.setattr(relink_mod, "LOOK", 0.01)
    monkeypatch.setattr(relink_mod.machsel, "resolve", lambda spec, ports=None: REAL)
    monkeypatch.setattr(RealLive, "hold", lambda self, why=None, keep_label=False: None)  # (the fake session has no runner)


class Fake:
    """A session stand-in with the real session's teardown surface (tests/livestub.py session_stub): its close appends to `trace`, and raises when asked."""

    def __init__(self, trace: list, close_raises: bool = False):
        self.__dict__.update(vars(session_stub()))
        self.trace, self.close_raises, self.closed = trace, close_raises, False

    def close(self, stop: bool = True) -> None:
        self.closed = True
        self.trace.append("closed")
        if self.close_raises:
            raise RuntimeError("close failed")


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


def make_live() -> RealLive:
    absent = Session.absent("no USB device with serial 'D6B0C1' is plugged in")
    return RealLive(cast(Any, absent), machsel.parse("real:sn:D6B0C1"), {}, lambda m: None, None, 1.0)


def port_is_unmarked() -> bool:
    return not CalStore().held_path().exists() and owner.read() is None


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
    live.swap = cast(Any, SignalLock(reached, DEMOTE))  # (the relink's own acquires do not signal: only the demote thread's)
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
    live.port.serial_token = CalStore().claim_serial("/dev/cu.usbmodem9", "host.server real:D6B0C1")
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
    real_claim = CalStore.claim_serial

    def claim_then_halt(self, device, label):
        token = real_claim(self, device, label)
        relink.request_stop()  # stop() arrives during the claim
        return token

    monkeypatch.setattr(CalStore, "claim_serial", claim_then_halt)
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
    live.port.serial_token = CalStore().claim_serial("/dev/cu.usbmodem9", "host.server real:D6B0C1")
    live.end.shutdown()
    assert any("closing the session failed: RuntimeError: close failed" in r.getMessage() for r in caplog.records)  # (the host's jsonlog record)
    assert log == ["closed"] and live.port.serial_token is None
    assert port_is_unmarked()


def test_a_demote_whose_close_raises_still_lets_the_port_go():
    log: list = []
    live = make_live()
    live.session = cast(Any, Fake(log, close_raises=True))
    live.port.serial_token = CalStore().claim_serial("/dev/cu.usbmodem9", "host.server real:D6B0C1")
    with pytest.raises(RuntimeError, match="close failed"):
        live.demote("the cable is pulled")
    assert log == ["closed"] and live.absent and live.port.serial_token is None
    assert port_is_unmarked()


def test_a_release_the_store_cannot_make_stays_pending_and_a_retry_clears_it(monkeypatch):
    """The first release cannot take the calibration store's lock. The demote still starts its relink without raising, the claim is kept
    pending (not lost, not raised), and a retry clears the marker and the note."""
    live = make_live()
    live.thread = cast(Any, SimpleNamespace(is_alive=lambda: True))
    token = CalStore().claim_serial("/dev/cu.usbmodem9", "host.server real:D6B0C1")
    live.port.serial_token = token
    real_release = CalStore.release_serial
    calls: list = []

    def first_refused(self, tok):
        calls.append(tok)
        if len(calls) == 1:
            raise Conflict("calibration busy: the lock stayed taken", "locked")
        return real_release(self, tok)

    monkeypatch.setattr(CalStore, "release_serial", first_refused)
    live.demote("the cable is pulled", first=3600.0)  # must not raise; the relink's first try is an hour off
    relinks = [c for c in live.companions if isinstance(c, relink_mod.Relink)]
    assert len(relinks) == 1 and relinks[0].is_alive()  # started, and waiting
    assert live.absent and live.port.serial_token is None and live.port.pending_release == [token]
    assert CalStore().held_path().exists()  # the marker is still there: the release is pending
    live.retry_pending_release()
    assert live.port.pending_release == [] and port_is_unmarked()
    relinks[0].stop()


def test_two_retries_at_once_release_each_pending_claim_once(monkeypatch):
    """An old relink's retry (still running after its join timed out) can run beside the shutdown's retry. The second waits at the retry lock
    for the first, finds nothing left to release, and raises nothing: each pending claim is released once."""
    live = make_live()
    token = CalStore().claim_serial("/dev/cu.usbmodem9", "host.server real:D6B0C1")
    live.port.pending_release.append(token)
    real_release = CalStore.release_serial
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

    monkeypatch.setattr(CalStore, "release_serial", gated)
    live.port.retry_lock = cast(Any, SignalLock(reached, "retry-second"))  # (the second retry signals that it is at the lock)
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


class _NoRelink:
    """A relink that is never tried: the swap's freeze is what these tests are about."""

    def __init__(self, *a, **k):
        pass

    def start(self):
        pass

    def request_stop(self):
        pass

    def stop(self):
        return True


def _stop_freezes(live: RealLive) -> None:
    live.stops.admit("stop-key", "stop", True, {"type": "power", "action": "stop"}, frozenset())
    live.stops.give_token()


def test_a_stop_freeze_survives_a_demote_and_an_adopt(monkeypatch):
    """Round 12 #145: the freeze is the served machine's, not the session's. A Stop, a cable pull (demote: a new absent session) and a re-plug
    (adopt: the new session) keep it, so the trim still refuses and nothing ramps a leg the Stop held."""
    import host.served.relink as relink_mod2

    monkeypatch.setattr(relink_mod2, "Relink", _NoRelink)
    live = make_live()
    _stop_freezes(live)
    assert live.session.host.trim_frozen
    live.demote("the cable is pulled")
    assert live.session.host.trim_frozen, "the demote lost the freeze"
    with pytest.raises(ValueError, match="froze the trim"):
        live.stops.trim_check(None)
    live.adopt(Session.absent("re-plugged"), REAL)
    assert live.session.host.trim_frozen, "the adopt lost the freeze"
    with pytest.raises(ValueError, match="froze the trim"):
        live.stops.trim_check(None)


def test_a_crank_rig_freeze_survives_a_demote_and_an_adopt(monkeypatch):
    """Round 12 #145, the crank rig: the same swap (its adopt also attaches the crank engine, which is not what this checks)."""
    import host.served.relink as relink_mod2
    import host.served.realbuild as realbuild
    from host.contract import verbs

    monkeypatch.setattr(relink_mod2, "Relink", _NoRelink)
    monkeypatch.setattr(realbuild, "attach", lambda *a, **k: None)
    live = make_live()
    live.rig_kind = verbs.CRANK
    _stop_freezes(live)
    live.demote("the cable is pulled")
    live.adopt(Session.absent("re-plugged"), REAL)
    assert live.session.host.trim_frozen, "the crank rig's swap lost the freeze"
    with pytest.raises(ValueError, match="froze the trim"):
        live.stops.trim_check(None)


def test_a_session_opened_before_a_stop_shares_the_cell_the_stop_froze():
    """The binding is the mechanism: a session's host reads the machine's cell (StopAdmission.bind), not a copy of it."""
    live = make_live()
    fresh = Session.absent("another")
    live.stops.bind(fresh)
    fresh.host.trim_frozen = True
    assert live.stops.freeze.value is True, "a session's freeze is not the machine's"


def test_a_demote_whose_recording_finish_raises_still_closes_and_lets_the_port_go(monkeypatch, caplog):
    """The recording's end is best effort (as in the shutdown): a finish that raises is said, and the demote still swaps the session, closes
    the old one and lets the port go. Before, finish ran outside the close's try, so the raise left the session and its port claim in place."""
    from host.served import realsessionrec

    def boom(live, ended):
        raise RuntimeError("the recording's worker is gone")

    log: list = []
    live = make_live()
    live.session = cast(Any, Fake(log))
    live.port.serial_token = CalStore().claim_serial("/dev/cu.usbmodem9", "host.server real:D6B0C1")
    monkeypatch.setattr(realsessionrec, "finish", boom)
    live.demote("the cable is pulled")
    assert any("recording" in r.getMessage() for r in caplog.records)  # (the host's jsonlog record)
    assert log == ["closed"] and live.absent and live.port.serial_token is None
    assert port_is_unmarked()


def _recording(name: str = "r1", *, detach_raises: bool = False) -> SimpleNamespace:
    """A session recording with five ticks, as the tap leaves it. Its `calls` record each step the demote makes on it (detach, and the save
    the test's save_soon makes), so a test sees a step that was skipped, not only the ones that ran; its detach may raise."""
    calls: list[str] = []

    def detach() -> None:
        calls.append("detach")
        if detach_raises:
            raise OSError("the tap is gone")

    return SimpleNamespace(name=name, t0=0.0, ticks=lambda: 5, detach=detach, calls=calls)


def _demote_with_recording(monkeypatch, rec, *, log_add_raises: bool):
    """A demote with a session recording under way. Returns (saved, page frames, session's trace, live). The session's event log records
    `log.add` into `rec.calls`, and raises when asked; save_soon records the save into `rec.calls` too."""
    from host.served import realrecord

    saved: list = []

    def save(live, r, ended):
        r.calls.append("save")
        saved.append((r.name, ended))

    monkeypatch.setattr(realrecord, "save_soon", save)

    def log_add(*a: object, **k: object) -> None:
        rec.calls.append("log.add")
        if log_add_raises:
            raise OSError("the event log is full")

    out: list = []
    trace: list = []
    absent = Session.absent("no USB device with serial 'D6B0C1' is plugged in")
    live = RealLive(cast(Any, absent), machsel.parse("real:sn:D6B0C1"), {}, out.append, None, 1.0)
    fake = Fake(trace)
    fake.__dict__["log"] = SimpleNamespace(add=log_add)  # (the session's event log)
    live.session = cast(Any, fake)
    live.recs.session_rec = cast(Any, rec)
    live.port.serial_token = CalStore().claim_serial("/dev/cu.usbmodem9", "host.server real:D6B0C1")
    live.demote("the cable is pulled")
    return saved, out, trace, live


def test_a_demote_whose_recording_log_add_raises_saves_it_and_tells_the_page(monkeypatch):
    """#176: a raising event-log write is said to the page (an error naming the recording); the recording is saved, the session closed, the
    port let go. #185: the detach still runs after the raise (each step on its own; a `break` would leave the tap on the closed session)."""
    rec = _recording()
    saved, out, trace, live = _demote_with_recording(monkeypatch, rec, log_add_raises=True)
    assert rec.calls == ["log.add", "detach", "save"], rec.calls
    assert live.recs.session_rec is None and saved == [("r1", "closed")]
    assert [m for m in out if m.get("type") == "error" and "r1" in m.get("message", "")], out
    assert trace == ["closed"] and live.absent and live.port.serial_token is None
    assert port_is_unmarked()


def test_a_demote_whose_recording_detach_raises_saves_it_and_tells_the_page(monkeypatch):
    """#176: the same for a raising detach: the event-log step still runs, the recording is saved with what it has, the page is told."""
    rec = _recording(detach_raises=True)
    saved, out, trace, live = _demote_with_recording(monkeypatch, rec, log_add_raises=False)
    assert rec.calls == ["log.add", "detach", "save"], rec.calls
    assert live.recs.session_rec is None and saved == [("r1", "closed")]
    assert [m for m in out if m.get("type") == "error" and "r1" in m.get("message", "")], out
    assert trace == ["closed"] and live.absent and live.port.serial_token is None
    assert port_is_unmarked()


def test_a_demote_whose_recording_log_add_and_detach_both_raise_still_saves_and_tells_the_page(monkeypatch):
    """#185: both steps raise: each runs, the recording is saved, and the page is told about both failures (one error frame)."""
    rec = _recording(detach_raises=True)
    saved, out, trace, live = _demote_with_recording(monkeypatch, rec, log_add_raises=True)
    assert rec.calls == ["log.add", "detach", "save"], rec.calls
    assert live.recs.session_rec is None and saved == [("r1", "closed")]
    msgs = [m["message"] for m in out if m.get("type") == "error" and "r1" in m.get("message", "")]
    assert len(msgs) == 1 and "event log is full" in msgs[0] and "tap is gone" in msgs[0], out
    assert trace == ["closed"] and live.absent and live.port.serial_token is None
    assert port_is_unmarked()


def test_a_rec_start_whose_device_is_demoted_meanwhile_is_refused_and_records_nothing(monkeypatch):
    """#184: a demote between `rec start`'s read of the session and its attach (injected at the recording's construction) swaps the session
    away. The start is refused with the device gone, and nothing is attached to the closed host: no session recording is left on."""
    from host.served import realsessionrec

    out: list = []
    absent = Session.absent("no USB device with serial 'D6B0C1' is plugged in")
    live = RealLive(cast(Any, absent), machsel.parse("real:sn:D6B0C1"), {}, out.append, None, 1.0)
    trace: list = []
    fake = Fake(trace)
    live.session = cast(Any, fake)
    live.port.serial_token = CalStore().claim_serial("/dev/cu.usbmodem9", "host.server real:D6B0C1")
    real_rec = realsessionrec.realrecord.ServedRecording

    attached: list = []

    def demoted_meanwhile(*a, **k):
        rec = real_rec(*a, **k)
        rec.attach = lambda *x, **y: attached.append(x)  # (the tap itself needs a real host: this records only that it was attached)
        live.demote("the cable is pulled")  # the device goes between the start's read and its attach
        return rec

    monkeypatch.setattr(realsessionrec.realrecord, "ServedRecording", demoted_meanwhile)
    with pytest.raises(ValueError, match="device went away"):
        realsessionrec.start(live, "r1", None)
    assert attached == [] and live.recs.session_rec is None, "a recording was attached to the closed session"
    assert trace == ["closed"] and live.absent and port_is_unmarked()
