"""The swap's freeze and its recording (host/served/reallive.py `swap`): a stop freeze, a crank-rig freeze and a demote's recording survive a demote and an adopt; pure like tests/test_relink_swap.py."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest

from host.session import machsel
from host.cal.calstore import CalStore
from host.served.reallive import RealLive
from host.served.realsession import Session

from tests.relink_box import REAL, Fake, isolate, make_live, port_is_unmarked


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    isolate(tmp_path, monkeypatch)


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
    from host.served import runfiles

    saved: list = []

    def save(live, r, ended):
        r.calls.append("save")
        saved.append((r.name, ended))

    monkeypatch.setattr(runfiles, "save_soon", save)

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
        rec.attach = lambda *x, **y: attached.append(
            x
        )  # (the tap itself needs a real host: this records only that it was attached)
        live.demote("the cable is pulled")  # the device goes between the start's read and its attach
        return rec

    monkeypatch.setattr(realsessionrec.realrecord, "ServedRecording", demoted_meanwhile)
    with pytest.raises(ValueError, match="device went away"):
        realsessionrec.start(live, "r1", None)
    assert attached == [] and live.recs.session_rec is None, "a recording was attached to the closed session"
    assert trace == ["closed"] and live.absent and port_is_unmarked()
