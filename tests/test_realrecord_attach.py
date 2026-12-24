"""host/served/realrecord.py ServedRecording.attach is all or nothing: a step that raises after the tap is installed leaves no tap, log
observer or sent log behind (a recording that failed to start must not keep the host tapped). One recording hands the ticks on to the
next with none in neither, though they come on a thread that waits for no hand-over (host/served/realsessionrec.py)."""

from types import SimpleNamespace

import pytest

from host.rtclient.protocol import TapeSample
from host.served import realrecord, realsessionrec
from tests.livestub import host_stub, live_stub, resting_machine, runner_stub, session_stub


class _BadRate:
    """Converting the rate fails after set_recording has installed the sent log."""

    def __float__(self):
        raise RuntimeError("rate unavailable")


def test_a_failed_attach_leaves_nothing_tapped(monkeypatch):
    monkeypatch.setattr(realrecord.tape, "calibration_identity", lambda: {"calibration_sha": "x"})
    host = host_stub()
    machine = SimpleNamespace(msg=None, link=None)
    log = SimpleNamespace(observer=None)
    runner = runner_stub(rate=_BadRate())
    rec = realrecord.ServedRecording("attach_rollback", "label", {"kind": "session"})
    with pytest.raises(RuntimeError, match="rate unavailable"):
        rec.attach(host, machine, runner, log=log)
    assert "tick" not in host.__dict__ and "frame" not in host.__dict__, "the tap's wrappers were left on the host"
    assert log.observer is None, "the log's observer was left on the log"
    assert runner.sent_log is None, "the runner's sent log was left on"


def test_the_hub_ball_is_recorded_on_the_run(monkeypatch):
    """#1279: a REAL run records which ball the hub was started with; a caller that does not say records null (unknown), never a guess."""
    monkeypatch.setattr(realrecord.tape, "calibration_identity", lambda: {"calibration_sha": "x"})
    rec = realrecord.ServedRecording("ball_identity", "label", {"kind": "session"})
    rec.attach(
        host_stub(),
        SimpleNamespace(msg=None, link=None),
        runner_stub(),
        log=SimpleNamespace(observer=None),
        ball="pingpong",
    )
    assert rec.meta["ball_type"] == "pingpong"
    unknown = realrecord.ServedRecording("ball_unknown", "label", {"kind": "session"})
    unknown.attach(host_stub(), SimpleNamespace(msg=None, link=None), runner_stub(), log=SimpleNamespace(observer=None))
    assert unknown.meta["ball_type"] is None


def _ticks(first: int, n: int) -> list[TapeSample]:
    zero = (0.0,) * 6
    return [TapeSample(i / 800, zero, zero, i, 0, 0x3F, zero, i / 800, zero) for i in range(first, first + n)]


def _live_recording(monkeypatch, tmp_path):
    """A served machine whose automatic recording is on and holds ticks 0 to 7."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    host = host_stub()
    machine = resting_machine(timed=lambda ticks: [(s.link_s, s) for s in ticks])
    live = live_stub(spec="emu", session=session_stub(host=host, machine=machine, runner=runner_stub(host=host)))
    live.session.runner.machine = machine
    realsessionrec.roll_auto(live, None)
    live.session.runner.on_tape(_ticks(0, 8))
    return live


def test_ticks_that_come_during_a_hand_over_are_in_one_of_the_two_recordings(monkeypatch, tmp_path):
    live = _live_recording(monkeypatch, tmp_path)
    first, identity = live.recs.session_rec, realrecord.tape.calibration_identity

    def slow_identity() -> dict:  # (what the next one reads as it attaches: ticks come meanwhile)
        live.session.runner.on_tape(_ticks(8, 3))
        return identity()

    monkeypatch.setattr(realrecord.tape, "calibration_identity", slow_identity)
    realsessionrec.roll_auto(live, first)
    live.session.runner.on_tape(_ticks(11, 4))
    second = live.recs.session_rec
    assert second is not first and first.meta["loop"]["ticks"] == 8
    assert (first.ticks(), second.ticks()) == (8, 7)


def test_a_start_that_fails_after_it_took_the_ticks_over_leaves_nothing_tapped(monkeypatch, tmp_path):
    live = _live_recording(monkeypatch, tmp_path)
    first, rec = live.recs.session_rec, realrecord.ServedRecording("trial", "trial", {"kind": "script"})
    with pytest.raises(ValueError, match="a Stop came"):
        with realsessionrec.handover(live, live.session) as given, live.session.runner.lock:
            realsessionrec.yield_auto(live, rec, given)
            raise ValueError("a Stop came")
    live.session.runner.on_tape(_ticks(8, 3))
    assert (first.ticks(), rec.ticks()) == (8, 0)
