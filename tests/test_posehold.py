"""the waypoints script (hwc.serve.routines.shape) and host/session/posehold.py windows: with one move and one dwell for every pose (the camera stage's poses through the hub): each pose held after a min-jerk move, the dwells
measured in script time, refused input named."""

import numpy as np
import pytest
from hwc.serve.routines.shape import waypoints
from host.session.posehold import windows

POSES = np.array([[0.0, 0.0, 2.0, 0.0, 0.0, 0.0], [3.0, -2.0, 1.0, 0.5, -0.5, 1.0], [-4.0, 1.0, -2.0, -1.0, 0.5, 0.0]])


def pose_hold(poses, dwell, move):
    return waypoints(poses, [move] * len(poses), [dwell] * len(poses))


def test_each_dwell_sits_on_its_pose():
    s = pose_hold(POSES, dwell=1.0, move=0.8)
    for (a, b), p in zip(windows(len(POSES), 1.0, 0.8), POSES, strict=True):
        mid = (a + b) / 2
        assert np.allclose(s.trajectory(mid), p, atol=1e-9)


def test_it_starts_at_home_and_ends_on_the_last_pose():
    s = pose_hold(POSES, dwell=1.0, move=0.8)
    assert np.allclose(s.trajectory(0.0), 0.0)
    assert np.allclose(s.trajectory(s.duration), POSES[-1])
    assert s.duration == pytest.approx(3 * 1.8)


def test_each_move_is_min_jerk_still_at_both_ends():
    s = pose_hold(POSES, dwell=1.0, move=0.8)
    h = 1e-4
    for k in range(len(POSES)):
        t0 = k * 1.8
        vel_start = (s.trajectory(t0 + h) - s.trajectory(t0)) / h
        vel_end = (s.trajectory(t0 + 0.8) - s.trajectory(t0 + 0.8 - h)) / h
        assert np.abs(vel_start).max() < 1e-2 and np.abs(vel_end).max() < 1e-2


def test_the_windows_are_the_dwells_inside_the_script():
    w = windows(3, dwell=1.0, move=0.8)
    assert w == [pytest.approx((0.8, 1.8)), pytest.approx((2.6, 3.6)), pytest.approx((4.4, 5.4))]
    assert w[-1][1] <= 3 * 1.8 + 1e-12


@pytest.mark.parametrize("bad", [np.zeros((2, 5)), np.zeros(6), np.array([[np.nan] * 6])])
def test_poses_must_be_six_finite_numbers_per_row(bad):
    with pytest.raises(ValueError, match="waypoints"):
        pose_hold(bad, dwell=1.0, move=1.0)


def test_a_too_short_move_or_a_negative_dwell_is_refused_with_the_bound():
    with pytest.raises(ValueError, match="move"):
        pose_hold(POSES, dwell=1.0, move=0.2)
    with pytest.raises(ValueError, match="dwell"):
        pose_hold(POSES, dwell=-0.1, move=1.0)
