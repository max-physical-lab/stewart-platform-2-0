"""host/sense/marker.py on the ChArUco board: the corners are vision/target.py's board, a frame carries the corners it sees,
the analysers take a fixed id set NaN-padded, and the pose is fitted from the seen corners only."""

import numpy as np
import pytest

from hw.camera import Camera
from host.sense import marker as M
from vision.target import nominal


def test_the_marks_are_the_board_corners_from_its_single_source():
    t = M.BOARD  # the calibration plate's board (vision/plate.py)
    assert M.N_IDS == len(t.corners()) == 289 and M.USABLE.sum() == 144 and (M.USABLE == t.usable()).all()
    assert np.allclose(M.MARKS, nominal(t, 0.0, 0.0)[:, :2])
    assert np.allclose(M.MARKS + t.size() / 2, t.corners())  # corner i is ChArUco id i, the board centred on the plate


def test_pad_keeps_the_ids_and_nan_elsewhere():
    out = M.pad(np.array([0, 5]), np.array([[1.0, 2.0], [3.0, 4.0]]), n=8)
    assert out.shape == (8, 2)
    assert np.allclose(out[[0, 5]], [[1.0, 2.0], [3.0, 4.0]])
    assert np.isnan(out[[1, 2, 3, 4, 6, 7]]).all()
    assert np.isnan(M.pad(None, None)).all() and M.pad(None, None).shape == (M.N_IDS, 2)


def test_observe_keeps_only_the_corners_in_the_image(rig_json):
    cam = Camera(rig_json)
    px = np.tile([640.0, 480.0], (M.N_IDS, 1))  # every corner in the image
    px[7] = [-500.0, 0.0]  # a corner off the image
    ids, seen = M.observe(px, cam, 0.0, np.random.default_rng(0))
    assert 7 not in ids and len(ids) == M.N_IDS - 1
    assert np.allclose(seen, px[ids])  # no noise: the pixels as they are
    ids, _ = M.observe(px, cam, 0.0, np.random.default_rng(0), M.USABLE)  # the printed ones only
    assert set(ids) == set(np.flatnonzero(M.USABLE)) - {7} and not set(ids) & set(np.flatnonzero(~M.USABLE))


def test_a_frame_of_another_board_is_named_not_an_index_error():
    M.need_ids(np.array([0, 87]), 88)
    M.need_ids(np.array([], int), 88)
    with pytest.raises(ValueError, match="another board"):
        M.need_ids(np.array([3, 288]), 88)


def test_the_pose_comes_from_the_seen_corners_only(rig_json):
    cam = Camera(rig_json)
    local = M.local_of(cam)
    pose = np.array([2.0, -3.0, 4.0, 1.0, -1.0, 2.0])
    px = M.pixels(pose, cam, local)
    rng = np.random.default_rng(3)
    unseen = rng.choice(M.N_IDS, size=M.N_IDS // 2, replace=False)
    px[unseen] = np.nan  # half the corners not seen: NaN in the fixed id set
    x, cov = M.pose_from_pixels(px, cam, local, pose + rng.normal(0, 0.2, 6))
    assert np.abs(x - pose).max() < 1e-6, x
    assert cov.shape == (6, 6) and np.all(np.diag(cov) > 0)


def test_a_pose_needs_six_coordinates(rig_json):
    cam = Camera(rig_json)
    local = M.local_of(cam)
    px = np.full((M.N_IDS, 2), np.nan)
    px[:2] = M.pixels(np.zeros(6), cam, local)[:2]  # four coordinates seen
    with pytest.raises(ValueError, match="6 needed"):
        M.pose_from_pixels(px, cam, local, np.zeros(6))
