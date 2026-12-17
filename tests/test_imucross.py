"""The IMU cross-check at home (host/calrun/imucross.py, #1030, #1191): the camera trusts the zeros only when the plate IMU at rest agrees with
the FK of the calibrated reads (THRESHOLD_DEG), a stale IMU calibration never trusts, and no IMU window leaves the camera alone."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from host.calrun import imucross, zerostate
from host.rules import zeroswatch
from tests.livestub import host_stub, live_stub, resting_machine, session_stub


@pytest.mark.parametrize(
    "stale, got, state",
    [
        ("rev 9 changed zero", 0.2, imucross.REFUSE),  # a stale IMU calibration refuses even a clean tilt
        ("rev 9 changed zero", "no ESP", imucross.REFUSE),
        (None, "no ESP", imucross.UNAVAILABLE),  # no window: the camera alone, and the log says why
        (None, 0.0, imucross.OK),
        (None, zeroswatch.THRESHOLD_DEG - 1e-6, imucross.OK),
        (None, zeroswatch.THRESHOLD_DEG, imucross.REFUSE),  # the threshold itself refuses
        (None, 3.7, imucross.REFUSE),
        (None, float("inf"), imucross.REFUSE),  # the reads close no pose
        (None, float("nan"), imucross.REFUSE),
    ],
)
def test_the_verdict_table(stale, got, state):
    v = imucross.verdict(stale, got)
    assert v.state == state
    if state == imucross.UNAVAILABLE:
        assert "unavailable (no ESP)" in v.msg


def test_the_threshold_is_the_tilt_watch_threshold():
    assert zeroswatch.THRESHOLD_DEG == 1.5


class _Store:
    def __init__(self, log: list):
        self.log = log

    def update(self, actor, reason, fn, origin=None):
        self.log.append(("update", reason))
        doc = {"rev": 3, "zeros": None}
        fn(doc)
        return doc


def _vc() -> SimpleNamespace:
    session = session_stub(machine=resting_machine(zeros_unverified=None))
    return SimpleNamespace(live=live_stub(session=session), slip=SimpleNamespace(clear_if=lambda m, b: True))


def test_a_refused_cross_check_writes_no_trusted_zeros(monkeypatch):
    log: list = []
    monkeypatch.setattr(imucross, "check", lambda s: imucross.verdict(None, 4.0))
    monkeypatch.setattr(zerostate.calreads, "store", lambda s: _Store(log))
    monkeypatch.setattr(zerostate, "adopt_rev", lambda s, doc: log.append(("adopt", doc)))
    out = zerostate.trust_by_board(_vc())
    assert out["ok"] is False and out["msg"].startswith("zeros not trusted: imu cross-check")
    assert log == []  # nothing written, nothing adopted


@pytest.mark.parametrize("got", [0.4, "no ESP"])
def test_an_agreeing_or_absent_imu_lets_the_camera_trust(monkeypatch, got):
    log: list = []
    monkeypatch.setattr(imucross, "check", lambda s: imucross.verdict(None, got))
    monkeypatch.setattr(zerostate.calreads, "store", lambda s: _Store(log))
    monkeypatch.setattr(zerostate, "adopt_rev", lambda s, doc: log.append(("adopt", doc["rev"])))
    out = zerostate.trust_by_board(_vc())
    assert out["ok"] is True and out["rev"] == 3
    assert log == [("update", zerostate.REASON), ("adopt", 3)]
    assert ("unavailable" in out["msg"]) is isinstance(got, str)


def test_a_residual_at_home_is_what_the_check_reads_from_the_window(monkeypatch):
    """check() judges one window: the tilt the FK of the reads gives against the IMU's gravity (slipsolve.tilt_rms), refused over threshold."""
    cal = SimpleNamespace(A=np.eye(3))
    s = session_stub(host=host_stub(cad=object()), machine=resting_machine(status=lambda: None))
    monkeypatch.setattr(imucross, "store", lambda s: SimpleNamespace(history=lambda: []))
    monkeypatch.setattr(imucross.imucal, "stale_why", lambda h: None)
    monkeypatch.setattr(
        imucross.restwindow, "gravity_window", lambda s, st: (cal, np.zeros(6), np.array([0.0, 0.0, 1.0]))
    )
    monkeypatch.setattr(imucross.slipsolve, "tilt_rms", lambda ik, c, obs: 2.2)
    v = imucross.check(s)
    assert v.state == imucross.REFUSE and "2.20°" in v.msg
