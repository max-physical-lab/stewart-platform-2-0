"""The zero fault classes, recovered by the camera with no person (host/camera/visionzero.py): a leg a whole turn off, alternating legs a whole
turn off (the #1030 pattern the IMU cannot see), a fraction 3–5° off, and the rest pose's model error. Whole-turn faults are recovered wherever
the stills are taken (the camera picks the turn; the fraction off home stays the encoder's, #1690); a fraction is written near home only, where the
camera's crank is accurate. Each class is replayed through visionzero.calibrate with the stills faked (tests/test_visionzero.py's Fake and
apply_calls)."""

import numpy as np
import pytest

from host.camera import visionzero
from host.link.calmodel import TURN_DEG
from space.scene import home_pose
from tests.test_visionzero import REST, Fake, apply_calls, fake_row

READ = np.array([10.0, -10.0, 10.0, -10.0, 10.0, -10.0])  # fake_row's encoder crank (deg)
HOME = home_pose().tolist()


def _apply(monkeypatch, tmp_path, e, target="board", plate=None):
    calls = apply_calls(monkeypatch)
    row = {**fake_row(e, plate=plate), "target": target}
    r = visionzero.calibrate(Fake([row, row], tmp_path / "calib.json"))
    return calls, r


def _truth(e):
    return READ + np.asarray(e, float)


@pytest.mark.parametrize("target", ["board", "stickers"])
def test_one_leg_a_whole_turn_off_is_written_from_the_camera(monkeypatch, tmp_path, target):
    """One leg a whole turn off, stills with no plate pose (not near home): whole turns only from the camera's crank (keep_fraction), the fraction
    kept, the judging target recorded."""
    e = (0.1, 0.3, 0.1, 0.2, TURN_DEG, 0.1)
    calls, r = _apply(monkeypatch, tmp_path, e, target)
    ((legs, truth, _, origin, keep_fraction, camera, _),) = calls
    assert legs == list(range(6)) and r["ok"] is True and r["near"] is False
    assert keep_fraction is True and camera is False
    assert np.allclose(truth, _truth(e)) and origin["judged_by"] == target


@pytest.mark.parametrize("target", ["board", "stickers"])
@pytest.mark.parametrize("sign", [1, -1], ids=["up", "down"])
def test_alternating_legs_a_whole_turn_off_are_written_together(monkeypatch, tmp_path, sign, target):
    """#1030: legs 0, 2, 4 a whole turn one way and 1, 3, 5 the other (the pattern the IMU cannot see): all six whole turns are written from the
    camera, judged on the board or on the stickers; the fractions stay the encoder's away from home."""
    e = tuple(sign * TURN_DEG * (1 if i % 2 == 0 else -1) for i in range(6))
    calls, r = _apply(monkeypatch, tmp_path, e, target)
    ((legs, truth, _, _, keep_fraction, camera, _),) = calls
    assert legs == list(range(6)) and r["ok"] is True and np.allclose(truth, _truth(e))
    assert keep_fraction is True and camera is False


@pytest.mark.parametrize("off", [0.3, 3.0, 5.0])
def test_a_fraction_off_is_written_near_home(monkeypatch, tmp_path, off):
    """Near home the camera's crank is accurate (held-out p95 0.34°, #1690 evidence): a fraction 0.3–5° off is written as the camera's crank with
    the zeros trusted by the same commit, the residual kept in the zero's record."""
    e = (0.1, 0.3, 0.1, off, -off, 0.1)
    calls, r = _apply(monkeypatch, tmp_path, e, plate=HOME)
    ((legs, truth, _, origin, keep_fraction, camera, _),) = calls
    assert legs == list(range(6)) and np.allclose(truth, _truth(e)) and r["near"] is True
    assert keep_fraction is False and camera is True
    assert np.allclose(origin["residual_deg"], e, atol=1e-3)


def test_the_rest_pose_model_error_cannot_rewrite_any_zero_fraction(monkeypatch, tmp_path):
    """#1191/#1690: the unpowered rest's ~4° model error (−4.1, −3.1, +4.5 on legs 0/4/5) at the rest pose is the camera model's error there, not
    the zeros': stills at that pose take whole turns only, so the error never enters a fraction (it flipped sign between park and home, REAL
    12-22)."""
    e = (-4.09, 2.15, -1.40, 1.73, -3.06, 4.47)
    calls, r = _apply(monkeypatch, tmp_path, e, plate=REST)
    ((legs, truth, _, _, keep_fraction, camera, _),) = calls
    assert legs == list(range(6)) and np.allclose(truth, _truth(e))
    assert keep_fraction is True and camera is False and r["near"] is False
    assert "fraction is pending near home" in r["msg"]
