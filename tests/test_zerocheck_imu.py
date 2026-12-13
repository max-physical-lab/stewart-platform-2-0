"""The zeros check without a camera still (host/calrun/zerocheck.py run_imu): the plate IMU decides the safety bound only. Every leg's own
whole turn chosen alone marks the zeros safe `by: imu` and clears the refusal; accuracy stays flagged for the camera. A leg the IMU puts a
turn off, a refusal of the IMU, or a stop leaves the zeros unverified."""

from types import SimpleNamespace

import numpy as np
import pytest

from host.base.refused import Refused
from host.cal.calstore import CalStore
from host.cal import imucal
from host.calrun import imuturn, zerocheck
from host.link.calmodel import TURN
from tests.calfixtures import check_vc
from tests.zerofix import rezero_once


def _dark(monkeypatch):
    def no_still(_vc, label):
        raise ValueError(f"{label}: no trusted still in 3 tries (no board)")

    monkeypatch.setattr(zerocheck, "trusted_still", no_still)


def _reads(s):
    return np.asarray(s.machine.status().q, float) + s.calib.zero_error


def test_the_imu_marks_the_zeros_safe_and_leaves_accuracy_to_the_camera(tmp_path, monkeypatch):
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        _dark(monkeypatch)
        seen = {}
        monkeypatch.setattr(imuturn, "truth", lambda sess, legs, voided, writes: seen.setdefault("legs", legs) and _reads(sess))
        out = zerocheck.run(check_vc(s))
        owed = CalStore(path).read()["zeros"]
        assert out["ok"] and out["by"] == "imu" and out["accurate"] is False and "legs" not in owed
        assert seen["legs"] == [0]  # (the re-zero's leg: the others keep their verdict)
        z = CalStore(path).read()["zeros"]
        assert z["safe"] is True and z["checked"] is False and z["by"] == "imu"
        assert s.machine.zeros_unverified is None and s.machine.zeros_accuracy is not None
    finally:
        s.close()


def test_a_leg_the_imu_puts_a_turn_off_keeps_the_zeros_unverified(tmp_path, monkeypatch):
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
def test_the_imus_refusal_keeps_the_zeros_unverified(tmp_path, monkeypatch, err):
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


@pytest.mark.parametrize("case", ["stopping", "already_safe"])
def test_no_imu_after_a_stop_or_for_accuracy_alone(tmp_path, monkeypatch, case):
    s, path = rezero_once(tmp_path, monkeypatch)
    try:
        _dark(monkeypatch)
        monkeypatch.setattr(imuturn, "truth", lambda *a: pytest.fail("the IMU must not run"))
        vc = check_vc(s)
        if case == "stopping":
            vc = SimpleNamespace(**{**vars(vc), "stopping": lambda: True})
        else:
            CalStore(path).update("host:zerocheck", "safe (test)", lambda d: d["zeros"].update({"safe": True}))
        out = zerocheck.run(vc)
        assert not out["ok"] and "by" not in out
    finally:
        s.close()


def test_a_rezero_owes_the_legs_it_set_and_whatever_was_still_owed():
    assert zerocheck.owed(None, [4, 1]) == [1, 4]
    assert zerocheck.owed({"safe": True, "checked": False}, [1]) == [1]  # (safe: the other legs keep their verdict)
    assert zerocheck.owed({"checked": False, "legs": [3]}, [1]) == [1, 3]
    assert zerocheck.owed({"safe": False, "why": "slipped"}, [1]) == list(range(6))  # (which legs is not known: all)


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
