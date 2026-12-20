"""The shadow observer compares only the samples received since its anchor."""

import numpy as np
import pytest
from scipy.spatial.transform import Rotation

from host.sense.motionalarm import MotionAlarm


def test_known_motion_and_executed_disagreement():
    source = object()
    start = Rotation.from_euler("xyz", [20, -10, 5], degrees=True)
    rate = np.array([0.0, 0.0, 0.4])
    watch = MotionAlarm(source, 3, 2.0, start.as_quat(), rate, 0.1)
    for i in range(1, 101):
        actual = start * Rotation.from_rotvec(rate * (i * 0.01))
        assert watch.observe(source, 3, 2.0 + i * 0.01, actual.as_quat(), rate) == pytest.approx(0.0, abs=1e-12)
    actual = start * Rotation.from_rotvec(rate * 1.01) * Rotation.from_euler("x", 1.35, degrees=True)
    assert watch.observe(source, 3, 3.01, actual.as_quat(), rate) == pytest.approx(np.radians(1.35), abs=1e-12)


def test_stale_session_and_generation_do_not_touch_current_anchor():
    source = object()
    watch = MotionAlarm(source, 1, 0, [0, 0, 0, 1], [0, 0, 0], 0.2)
    assert watch.observe(object(), 1, 20, [0, 0, 0, 1], [0, 0, 0]) is None
    assert watch.observe(source, 0, 20, [0, 0, 0, 1], [0, 0, 0]) is None
    assert watch.observe(source, 1, 0.1, [0, 0, 0, 1], [0, 0, 0]) == pytest.approx(0)
    watch.invalidate()
    assert watch.observe(source, 1, 0.2, [0, 0, 0, 1], [0, 0, 0]) is None


@pytest.mark.parametrize(
    "t,quat,rate",
    [
        (0, [0, 0, 0, 1], [0, 0, 0]),
        (0.3, [0, 0, 0, 1], [0, 0, 0]),
        (0.1, [0, 0, 0, 0], [0, 0, 0]),
        (0.1, [0, 0, 0, 1], [np.nan, 0, 0]),
        (0.1, [0, 0, 0, 1], [1e308, 1e308, 0]),
        (float("nan"), [0, 0, 0, 1], [0, 0, 0]),
    ],
)
def test_invalid_sample_or_gap_requires_a_new_anchor(t, quat, rate):
    source = object()
    watch = MotionAlarm(source, 1, 0, [0, 0, 0, 1], [0, 0, 0], 0.2)
    assert watch.observe(source, 1, t, quat, rate) is None
    assert watch.observe(source, 1, 0.1, [0, 0, 0, 1], [0, 0, 0]) is None


def test_storage_is_constant_and_no_future_sample_changes_a_result():
    source = object()
    watch = MotionAlarm(source, 1, 0, [0, 0, 0, 1], [0, 0, 0], 0.2)
    keys = set(vars(watch))
    first = watch.observe(source, 1, 0.1, [0, 0, 0, 1], [0, 0, 0])
    for i in range(2, 1002):
        assert watch.observe(source, 1, i / 10, [0, 0, 0, 1], [0, 0, 0]) == 0
    assert first == 0 and set(vars(watch)) == keys


def test_anchor_and_gap_policy_are_validated():
    with pytest.raises(ValueError):
        MotionAlarm(object(), 1, 0, [0, 0, 0, 0], [0, 0, 0], 1)
    with pytest.raises(ValueError):
        MotionAlarm(object(), 1, 0, [0, 0, 0, 1], [0, 0, 0], float("inf"))
