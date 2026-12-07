"""host/served/realrecord.py ServedRecording.attach is all or nothing: a step that raises after the tap is installed leaves no tap, log
observer or sent log behind (a recording that failed to start must not keep the host tapped)."""

from types import SimpleNamespace

import numpy as np
import pytest

from host.served import realrecord


class _Runner:
    """A runner whose rate read fails: the last step of attach, after the tap and the log observer are in place."""

    sent_log = None

    def mark(self):
        return 0

    @property
    def rate(self):
        raise RuntimeError("rate unavailable")


def test_a_failed_attach_leaves_nothing_tapped(monkeypatch):
    monkeypatch.setattr(realrecord.tape, "calibration_identity", lambda: {"calibration_sha": "x"})
    host = SimpleNamespace(t=0.0, tick=lambda t, st: np.zeros(6), frame=lambda f: None, setpoint=np.zeros(6), sync=SimpleNamespace(theta=0.0))
    machine = SimpleNamespace(msg=None, link=None)
    log = SimpleNamespace(observer=None)
    runner = _Runner()
    rec = realrecord.ServedRecording("attach_rollback", "label", {"kind": "session"})
    with pytest.raises(RuntimeError, match="rate unavailable"):
        rec.attach(host, machine, runner, log=log)
    assert "tick" not in host.__dict__ and "frame" not in host.__dict__, "the tap's wrappers were left on the host"
    assert log.observer is None, "the log's observer was left on the log"
    assert runner.sent_log is None, "the runner's sent log was left on"
