"""A moving comparison starts with the last uninterrupted confirmed rest."""

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from host.sense.motionpairs import Pair
from host.sense.motionwindow import MotionWindow


def pair(t, angle=0.0, rate=0.0):
    return Pair(t, Rotation.from_euler("x", angle).as_quat(), np.array([0.1 + rate, 0.0, 0.0]))


def rest(window, start=0.0):
    for tick in range(91):
        assert window.observe(pair(start + tick * 0.005), holding=True) is None


def test_rest_removes_bias_and_moving_difference_accumulates():
    window = MotionWindow()
    rest(window)
    assert window.observe(pair(0.455), holding=False) == pytest.approx(0.0, abs=1e-12)
    for tick in range(1, 41):
        time = 0.455 + tick * 0.005
        residual = window.observe(pair(time, angle=(time - 0.455) * 0.22, rate=0.4), holding=False)
    assert residual == pytest.approx(0.035)


def test_pre_move_gap_cannot_be_filled_by_later_moving_samples():
    window = MotionWindow()
    rest(window)
    assert window.observe(pair(0.5), holding=False) is None
    assert window.reason == "insufficient confirmed rest before motion"
    for tick in range(1, 121):
        assert window.observe(pair(0.5 + tick * 0.005), holding=False) is None
    rest(window, 1.105)
    assert window.observe(pair(1.56), holding=False) == pytest.approx(0.0, abs=1e-12)


def test_unsteady_reference_is_not_an_anchor():
    window = MotionWindow()
    for tick in range(91):
        window.observe(pair(tick * 0.005, angle=tick * 0.0001), holding=True)
    assert window.observe(pair(0.455), holding=False) is None
    assert window.reason == "pre-move attitude was not steady"
