"""Re-zeroing cranks live (host/rezero.py): the plan is pure; the operation runs on the emulated G474 (the C firmware), off and stopped,
with nothing moving, the calibration saved, and the host's zero following."""

import math

import numpy as np
import pytest

from host import calib as C
from host import machsel, rezero
from host.rezero import TURN
from host.realsession import Session

BASE = C.Calib((1, 2, 3, 4, 5, 6), (1, -1, 1, -1, 1, -1), (0, 1, -2, 3, 0, 5), (0.0,) * 6)


def test_plan_takes_the_nearest_whole_turn_and_leaves_the_least_zero():
    q = np.array([0.30, -0.10, 1.2, 0.0, 0.5, -0.9])
    truth = np.array([0.33, -0.10 + 3 * TURN + 0.04, 1.2 - 2 * TURN - 0.07, 0.0, 0.5, -0.9])
    k, new = rezero.plan(BASE, q, truth, [0, 1, 2])
    for i in (0, 1, 2):
        frame = math.floor((q[i] + round((truth[i] - q[i]) / TURN) * TURN) / TURN)
        assert k[i] == frame == new.turns[i] and abs(new.zero[i]) <= TURN / 2 + 1e-12
        assert q[i] + round((truth[i] - q[i]) / TURN) * TURN + new.zero[i] == pytest.approx(truth[i])
    assert new.turns[3:] == BASE.turns[3:] and new.zero[3:] == BASE.zero[3:]  # the others untouched
    with pytest.raises(ValueError):
        rezero.plan(BASE, np.full(6, np.nan), truth, [0])


def test_keep_fraction_changes_only_the_whole_turn_and_keeps_the_calibrated_zero():
    cal = C.Calib(BASE.legmap, BASE.sign, BASE.turns, (0.05, -0.1, 0.12, 0.0, -0.08, 0.0))
    q = np.array([0.30, -0.10, 1.2, 0.0, 0.5, -0.9])
    truth = q + cal.zero_error + np.array([0, 0, 2, 0, 0, 0]) * TURN + 0.03  # the truth is good to ~2°
    have = q + cal.zero_error
    want = have + np.round((truth - have) / TURN) * TURN
    _, new = rezero.plan(cal, q, want, [2])
    assert new.zero[2] == pytest.approx(cal.zero[2]) and new.zero[:2] == cal.zero[:2]
    assert (q[2] + 2 * TURN) // TURN == new.turns[2]


def _session():
    return Session.open(machsel.parse("emu"), scale=0.25, emu={"plant": "crude", "seed": 3}, prepare=False)


def test_rezero_while_off_and_stopped_moves_nothing_and_saves_the_calibration(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    s = _session()
    try:
        s.clock.sleep(5.0)  # booted: off
        assert s.machine.status().state == "off"
        before = s.machine.status().q.copy()
        truth = before + np.array([2, -1, 0, 0, 3, 0]) * TURN + np.radians([3.0, -2.0, 0, 0, 1.0, 0])
        out = rezero.rezero(s, truth, [0, 1, 4])
        s.clock.sleep(0.3)
        now = s.machine.status().q
        read = now + s.calib.zero_error
        assert np.allclose(read[[0, 1, 4]], truth[[0, 1, 4]], atol=1e-3)  # they read what they were told
        assert np.allclose(now[[2, 3, 5]], before[[2, 3, 5]], atol=1e-6)  # the others did not change
        assert s.machine.msg.cfg == s.machine.expect == s.calib.config().crc  # the G474 holds the new turns
        saved = C.load(tmp_path / "cal.json")
        assert saved.turns == s.calib.turns and saved.zero == s.calib.zero and out["legs"] == [0, 1, 4]
        assert s.host.cal is not None and np.allclose(s.host.cal, s.calib.zero_error)
        rezero.rezero(s, before, [0, 1, 4])  # back to the pose the platform really has (a pose of the rig: Enable needs one)
        s.clock.sleep(0.3)
        assert np.allclose((s.machine.status().q + s.calib.zero_error)[[0, 1, 4]], before[[0, 1, 4]], atol=1e-3)
        now = s.machine.status().q
        sent, send = [], s.machine.send

        def rec(q, t=None):
            st = s.machine.status()
            sent.append((np.array(q), st.q.copy(), st.state))
            return send(q, t)

        s.machine.send = rec
        s.power("enable")  # holds where it is: in the new frame, no leg is sent anywhere
        s.clock.sleep(2.0)
        assert s.machine.status().state == "on" and s.runner.failed is None
        on = [(q, r) for q, r, state in sent if state == "on"]
        assert len(on) > 100 and max(np.abs(q - r).max() for q, r in on) < np.radians(0.5)  # told what they read
        assert max(np.abs(on[i][0] - on[i - 1][0]).max() for i in range(1, len(on))) < np.radians(0.05)  # no tick moves a crank
        s.machine.send = send
        truth = before + np.array([0, 0, 1, 0, 0, 0]) * TURN
        out = rezero.rezero(s, truth, [2])  # on: stopped first, then relabelled
        assert s.machine.status().state == "stopped" and abs(out["read"][0] - truth[2]) < 1e-3
    finally:
        s.close()


def test_a_save_that_fails_after_origin_leaves_the_session_with_what_the_g474_holds(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    s = _session()
    try:
        s.clock.sleep(5.0)
        before = s.machine.status().q.copy()
        truth = before + np.array([1, 0, 0, 0, 0, 0]) * TURN

        def refuse(*a, **k):
            raise C.CalibrationError("busy")
        monkeypatch.setattr(C, "write_host", refuse)
        with pytest.raises(C.CalibrationError, match="NOT saved"):
            rezero.rezero(s, truth, [0], lock_timeout=0.05)
        s.clock.sleep(0.3)
        assert s.machine.msg.cfg == s.machine.expect == s.calib.config().crc  # session and G474 agree (the file is behind)
        assert not (tmp_path / "cal.json").exists()  # (nothing was written: the file is the one that is behind)
    finally:
        s.close()
