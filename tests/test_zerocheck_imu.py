"""The zeros check without a camera still (host/calrun/zerocheck.py run_imu): the plate IMU decides the safety bound only. A leg the IMU puts
a whole turn off, a refusal of the IMU, or a stop leaves the zeros doubted and refused; a clean IMU pass does not trust them either: only a camera
still trusts a zero (the calibration rewrite, phase 2)."""

from types import SimpleNamespace

import numpy as np
import pytest

from host.base.refused import Refused
from host.cal import imucal
from host.cal.calstore import CalStore
from host.calrun import imuturn, zerocheck
from host.link.calmodel import TURN
from host.rules import zeros
from tests.calfixtures import check_vc
from tests.zerofix import rezero_once


def _dark(monkeypatch):
    def no_still(_vc, label):
        raise ValueError(f"{label}: no trusted still in 3 tries (no board)")

    monkeypatch.setattr(zerocheck, "trusted_still", no_still)


def _reads(s):
    return np.asarray(s.machine.status().q, float) + s.calib.zero_error


def _state(path) -> zeros.Zeros:
    return zeros.Zeros.from_doc(CalStore(path).read())


def test_the_imu_decides_the_safety_bound_and_never_trusts_a_zero(tmp_path, monkeypatch):
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        _dark(monkeypatch)
        seen = {}
        monkeypatch.setattr(imuturn, "truth", lambda sess, legs, voided, writes: seen.setdefault("legs", legs) and _reads(sess))
        out = zerocheck.run(check_vc(s))
        assert not out["ok"] and out["by"] == "imu"  # no leg a whole turn off: still doubted until a camera still trusts it
        assert seen["legs"] == [0]  # (the re-zero's leg: the others keep their verdict)
        z = _state(path)
        assert z.state == zeros.DOUBTED and 0 in z.legs
        assert s.machine.zeros_unverified is not None
    finally:
        s.close()


def test_a_leg_the_imu_puts_a_turn_off_keeps_the_zeros_doubted(tmp_path, monkeypatch):
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        _dark(monkeypatch)
        before = CalStore(path).read()["zeros"]
        monkeypatch.setattr(imuturn, "truth", lambda sess, legs, voided, writes: _reads(sess) + np.array([-1, 0, 0, 0, 0, 0]) * TURN)
        out = zerocheck.run(check_vc(s))
        assert not out["ok"] and out["legs"] == [0] and out["turns"][0] == -1
        assert CalStore(path).read()["zeros"] == before and s.machine.zeros_unverified is not None
    finally:
        s.close()


@pytest.mark.parametrize("err", [Refused("zero.apply imu: the probes fit no whole turns alone"), ValueError("enable: the machine refused")])
def test_the_imus_refusal_keeps_the_zeros_doubted(tmp_path, monkeypatch, err):
    """A refusal, or the machine's own ValueError, is the check's answer, not a raise (the vision thread's job would die with it)."""
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        _dark(monkeypatch)

        def refuse(sess, legs, voided, writes):
            raise err

        monkeypatch.setattr(imuturn, "truth", refuse)
        out = zerocheck.run(check_vc(s))
        assert not out["ok"] and "no camera still" in out["msg"] and "the IMU" in out["msg"]
        assert s.machine.zeros_unverified is not None
    finally:
        s.close()


def test_no_imu_while_a_stop_is_pending(tmp_path, monkeypatch):
    s, _ = rezero_once(tmp_path, monkeypatch)
    try:
        _dark(monkeypatch)
        monkeypatch.setattr(imuturn, "truth", lambda *a, **k: pytest.fail("the IMU must not run"))
        vc = check_vc(s)
        vc = SimpleNamespace(**{**vars(vc), "stopping": lambda: True})
        out = zerocheck.run(vc)
        assert not out["ok"] and "by" not in out
    finally:
        s.close()


def test_no_imu_for_a_zero_already_trusted(tmp_path, monkeypatch):
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        CalStore(path).update(
            "host:zerocheck", "verified (test)", lambda d: d.update({"zeros": zeros.Zeros(zeros.TRUSTED, source=zeros.VISION, rev=d["rev"] + 1).to_doc()})
        )
        monkeypatch.setattr(imuturn, "truth", lambda *a, **k: pytest.fail("the IMU must not run"))
        out = zerocheck.run(check_vc(s))
        assert out["ok"] and out["msg"] == "no zeros to check" and "by" not in out
    finally:
        s.close()


def test_a_rezero_owes_the_legs_it_set_and_whatever_was_still_owed():
    assert zerocheck.owed(None, [4, 1]) == [1, 4]
    trusted = zeros.Zeros(zeros.TRUSTED, source=zeros.VISION, rev=3).to_doc()
    assert zerocheck.owed(trusted, [1]) == [1]  # (trusted: the other legs keep their verdict)
    doubted_legs = zeros.Zeros(zeros.DOUBTED, reason="re-zeroed legs [3]", legs=(3,), rev=5).to_doc()
    assert zerocheck.owed(doubted_legs, [1]) == [1, 3]
    unnamed = zeros.Zeros(zeros.DOUBTED, reason="slipped", rev=5).to_doc()
    assert zerocheck.owed(unnamed, [1]) == list(range(6))  # (which legs is not known: all)


@pytest.mark.parametrize("writes", [True, False])
def test_a_stale_imu_fit_decides_whole_turns_but_writes_no_zeros(tmp_path, monkeypatch, writes):
    """#895: after a re-zero the fit is older than the zeros; the check must still run (else Enable waits for a fit that needs Enable)."""
    s, _ = rezero_once(tmp_path, monkeypatch)

    def stale(*_):
        raise ValueError("stale")

    def reached(*_):
        raise LookupError("fits")

    try:
        monkeypatch.setattr(imucal, "refuse_stale", stale)
        monkeypatch.setattr(imuturn, "gravity", lambda *_: np.array([0.0, 0.0, 1.0]))
        monkeypatch.setattr(imuturn, "fits", reached)
        with pytest.raises(ValueError if writes else LookupError):
            imuturn.truth(s, [0], writes=writes)
    finally:
        s.close()
