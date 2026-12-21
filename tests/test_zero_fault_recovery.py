"""The zero fault classes, recovered by the camera with no person (host/camera/visionzero.py): a leg a whole turn off, alternating legs a whole
turn off (the #1030 pattern the IMU cannot see), a fraction 3–5° off, and the rest pose's model error. The camera is the absolute authority:
every class writes all six legs from the camera's crank, whatever the pose, the residual or the judging target. Each class is replayed through
visionzero.calibrate with the stills faked (tests/test_visionzero.py's Fake and apply_calls)."""

import numpy as np
import pytest

from host.camera import visionzero
from host.link.calmodel import TURN_DEG
from tests.test_visionzero import Fake, apply_calls, fake_row

READ = np.array([10.0, -10.0, 10.0, -10.0, 10.0, -10.0])  # fake_row's encoder crank (deg)


def _apply(monkeypatch, tmp_path, e, target="board"):
    calls = apply_calls(monkeypatch)
    row = {**fake_row(e), "target": target}
    r = visionzero.calibrate(Fake([row, row], tmp_path / "calib.json"))
    return calls, r


def _truth(e):
    return READ + np.asarray(e, float)


@pytest.mark.parametrize("target", ["board", "stickers"])
def test_one_leg_a_whole_turn_off_is_written_from_the_camera(monkeypatch, tmp_path, target):
    """One leg a whole turn off: all six legs are written at the camera's crank, the judging target recorded."""
    e = (0.1, 0.3, 0.1, 0.2, TURN_DEG, 0.1)
    calls, r = _apply(monkeypatch, tmp_path, e, target)
    ((legs, truth, _, origin),) = calls
    assert legs == list(range(6)) and r["ok"] is True
    assert np.allclose(truth, _truth(e)) and origin["judged_by"] == target


@pytest.mark.parametrize("target", ["board", "stickers"])
@pytest.mark.parametrize("sign", [1, -1], ids=["up", "down"])
def test_alternating_legs_a_whole_turn_off_are_written_together(monkeypatch, tmp_path, sign, target):
    """#1030: legs 0, 2, 4 a whole turn one way and 1, 3, 5 the other (the pattern the IMU cannot see): all six are written, judged on the board
    or on the stickers."""
    e = tuple(sign * TURN_DEG * (1 if i % 2 == 0 else -1) for i in range(6))
    calls, r = _apply(monkeypatch, tmp_path, e, target)
    ((legs, truth, _, _),) = calls
    assert legs == list(range(6)) and r["ok"] is True and np.allclose(truth, _truth(e))


@pytest.mark.parametrize("off", [0.3, 3.0, 5.0])
def test_a_fraction_off_is_written_whatever_the_pose(monkeypatch, tmp_path, off):
    """No threshold and no pose split: a fraction 0.3–5° off is written as the camera's crank, the residual kept in the zero's record."""
    e = (0.1, 0.3, 0.1, off, -off, 0.1)
    calls, _ = _apply(monkeypatch, tmp_path, e)
    ((legs, truth, _, origin),) = calls
    assert legs == list(range(6)) and np.allclose(truth, _truth(e))
    assert np.allclose(origin["residual_deg"], e, atol=1e-3)


def test_the_rest_pose_model_error_is_written_from_the_camera(monkeypatch, tmp_path):
    """#1191: the unpowered rest's ~4° model error (−4.1, −3.1, +4.5 on legs 0/4/5) is written from the camera's crank like any other residual."""
    e = (-4.09, 2.15, -1.40, 1.73, -3.06, 4.47)
    calls, _ = _apply(monkeypatch, tmp_path, e)
    ((legs, truth, _, _),) = calls
    assert legs == list(range(6)) and np.allclose(truth, _truth(e))
