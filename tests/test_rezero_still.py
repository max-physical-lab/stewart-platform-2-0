"""Camera-still re-zeroing (host/calrun/rezero.py, split from tests/test_rezero.py by the module-size ratchet): writes paired
with a camera still plan one round from the still's reads, measure the still's age against the latency budget, and keep the
fraction away from home."""

import math
import time
from dataclasses import replace

import numpy as np
import pytest

from host.cal import calib as C
from host.calrun import rezero
from host.cal.calstore import CalStore
from host.calrun.rezero import TURN
from tests.calfixtures import seed_cal
from tests.emufix import crude_session, wait_booted


def test_a_camera_still_rezero_never_plans_a_second_round_from_a_newer_read(tmp_path, monkeypatch):
    """#1690 review: a write paired with a camera still (`still_read`) plans only from that still's reads, in one round. Its first round
    reads wrong after ORIGIN (the plan's zero two degrees out, as in test_failed_rezero_rolls_back_origin): the write refuses and rolls
    back after that one round — no second round plans from a still newer than the camera's, at whatever pose the machine since took."""
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    s = crude_session()
    try:
        wait_booted(s)
        seed_cal(s.calib, path)  # the file as it stands before the operation (rev 1)
        keys = {k: C.load(path).to_json()[k] for k in ("legmap", "sign", "turns", "zero")}
        q0 = s.machine.status().q.copy()
        truth = q0 + np.array([1, 0, 0, 0, 0, 0]) * TURN
        still_read = q0 + s.calib.zero_error  # the camera still's paired calibrated reads
        real_plan, before, plans = rezero.plan, s.calib, []

        def wrong_zero(calib, q, want, legs):  # the plan's zero, two degrees out: ORIGIN lands, the leg reads wrong
            plans.append(1)
            k, new = real_plan(calib, q, want, legs)
            return k, replace(new, zero=tuple(z + math.radians(2.0) for z in new.zero))

        monkeypatch.setattr(rezero, "plan", wrong_zero)
        with pytest.raises(ValueError, match="off after one try"):
            rezero.rezero(s, truth, [0], still_read=still_read, still_at=time.time())
        assert plans == [1]  # (one round planned, from the still's reads: never a newer one)
        s.clock.sleep(0.3)
        assert np.abs(s.machine.status().q - q0).max() < 1e-6  # the frame is back
        assert s.calib.turns == before.turns and s.calib.zero == before.zero
        on_disk = CalStore(path).read()
        assert {k: on_disk[k] for k in keys} == keys and "pending" not in on_disk
        assert on_disk["last_abort"]["rolled_back"] is True
    finally:
        s.close()


def test_a_camera_still_write_without_the_stills_time_or_past_its_budget_refuses(tmp_path, monkeypatch):
    """#1690 round 3: a write paired with a camera still measures the still's age against the latency budget the match bound assumes
    ((0.25 − 0.05)° at 0.026°/s held creep ≈ 7.7 s, rezero.STILL_WRITE_MAX_S). No time (None) is not a silent pass, and a still older than
    the budget refuses before anything is journalled or moved."""
    path = tmp_path / "cal.json"
    monkeypatch.setenv("SP2_CALIBRATION", str(path))
    s = crude_session()
    try:
        wait_booted(s)
        seed_cal(s.calib, path)
        q0 = s.machine.status().q.copy()
        still_read = q0 + s.calib.zero_error
        with pytest.raises(ValueError, match="still's time"):
            rezero.rezero(s, q0, [0], still_read=still_read)
        with pytest.raises(ValueError, match="old"):
            rezero.rezero(s, q0, [0], still_read=still_read, still_at=time.time() - (rezero.STILL_WRITE_MAX_S + 5.0))
        assert "pending" not in CalStore(path).read()  # (nothing was journalled: both refused before the write)
    finally:
        s.close()


def test_a_turns_only_camera_rezero_keeps_the_fraction_and_leaves_the_zeros_doubted(tmp_path, monkeypatch):
    """#1690: a camera truth good to a few degrees (away from home) written with keep_fraction and camera=False takes the whole turn it picks and
    keeps each leg's calibrated fraction; the zeros are not trusted (doubted in file and machine until a still near home)."""
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    s = crude_session()
    try:
        wait_booted(s)
        seed_cal(s.calib, tmp_path / "cal.json")
        fraction, turns = s.calib.zero_error.copy(), s.calib.turns
        truth = s.machine.status().q + s.calib.zero_error + np.array([TURN + 0.05, 0, 0, 0, 0, 0])
        rezero.rezero(s, truth, [0], keep_fraction=True, camera=False)
        assert s.calib.turns[0] == turns[0] + 1
        assert np.allclose(s.calib.zero_error, fraction, atol=1e-9)
        doc = CalStore(tmp_path / "cal.json").read()
        assert doc["zeros"]["state"] == "doubted" and s.machine.zeros_unverified is not None
    finally:
        s.close()
