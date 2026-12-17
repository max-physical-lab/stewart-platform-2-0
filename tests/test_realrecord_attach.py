"""host/served/realrecord.py ServedRecording.attach is all or nothing: a step that raises after the tap is installed leaves no tap, log
observer or sent log behind (a recording that failed to start must not keep the host tapped)."""

from types import SimpleNamespace

import pytest

from host.served import realrecord
from tests.livestub import host_stub, runner_stub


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
