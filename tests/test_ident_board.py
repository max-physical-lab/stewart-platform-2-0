"""host/cal/boardfit.py, host/cal/boardhome.py on pixels through the rig's refracting camera model: a hidden camera offset, board
placement and print scale fitted from the reference poses; then one frame of a sagged platform whose cranks read wrong by whole
turns, a belt slip and a fold, re-homed on the calibration plate's printed corners and a remount of it (±0.05 mm). Pixel geometry only (no plant, no images: tests/test_vision_board.py has those)."""

import math
from dataclasses import replace

import numpy as np
import pytest

from hw.camera import Camera
from kin.crank import CrankIK
from host.cal import boardfit as BF
from host.cal import boardhome as BH
from tests.poses import CAM_POSES
from host.sense.geometry import moved
from host.sense.marker import BOARD, pixels
from vision.target import Target, nominal, placed

SAG = np.array([4.0, -6.0, -30.0, 3.0, -2.0, 5.0])  # a platform at rest where the re-home frame is taken


def board_world(cam0, target, seed):
    """(hidden params, the true camera, the true corners): the camera off its CAD place, the board put on by hand, printed 0.3 % off."""
    rng = np.random.default_rng(seed)
    d = np.r_[rng.normal(0, 1.7, 3), rng.normal(0, 0.6, 3), rng.normal(0, 3, 2), rng.normal(0, 2), rng.normal(0, 0.003)]
    cam = moved(BF.lens(cam0, target, True), [*d[:6], 0.0])
    return d, cam, placed(nominal(target, cam0.plate_top, cam0.plate_t), d[6:])


def board_reference(cam, local, seed, px_sd=0.1, ids=None):
    """The reference session: the board at tests/poses.py CAM_POSES, the host's pose the FK of calibrated encoders (docs/bringup.md §2: 0.05 mm / 0.008°)."""
    rng = np.random.default_rng(100 + seed)
    ids = np.arange(len(local)) if ids is None else ids
    out = []
    for p in CAM_POSES:
        p = np.asarray(p, float)
        px = pixels(p, cam, local[ids]) + rng.normal(0, px_sd, (len(ids), 2))
        out.append((p + np.r_[rng.normal(0, 0.05, 3), rng.normal(0, 0.008, 3)], ids, px))
    return out


@pytest.mark.parametrize("surface, seed", [("top", 0), ("top", 1), ("under", 2)])
def test_the_camera_and_the_board_placement_are_fitted_from_the_reference_poses(surface, seed, rig_json):
    cam0, t = Camera(rig_json), replace(BOARD, surface=surface)
    d, cam, local = board_world(cam0, t, seed)
    ids = np.flatnonzero(t.usable())  # the printed corners
    cal = BF.fit(cam0, t, board_reference(cam, local, seed, ids=ids))
    err = cal.d - d
    assert np.abs(err[:3]).max() < 0.25 and np.abs(err[6:8]).max() < 0.25, err  # mm: eye, placement
    assert np.abs(err[3:6]).max() < 0.15 and abs(err[8]) < 0.15 and abs(err[9]) < 5e-4, err  # deg (the camera's and the
    # board's yaw trade: ±10° of plate yaw separates them to ~0.06°), scale (it trades with the eye's height: 0.03 %)
    for pose in (
        SAG,
        np.array([-20.0, 15.0, 30.0, -6.0, 5.0, -12.0]),
    ):  # what it is for: the plate's pose read off a frame
        seen, _, _ = BH.plate_pose(cal, cam0, ids, pixels(pose, cam, local[ids]))
        assert np.abs(seen[:3] - pose[:3]).max() < 0.08 and np.abs(seen[3:] - pose[3:]).max() < 0.04, seen - pose
    assert cal.rms < 0.3  # px: the host's pose noise (0.05 mm ≈ 0.2 px) is most of it
    assert np.allclose(BF.BoardCal.from_json(cal.to_json()).d, cal.d)


def test_one_frame_rehomes_whole_turns_a_slip_and_a_fold(rig_json):
    cam0, ik, t = Camera(rig_json), CrankIK(rig_json), BOARD
    d, cam, local = board_world(cam0, t, 3)
    ids = np.flatnonzero(
        t.usable()
    )  # the printed corners (the plate's holes sit outside the seats' shadow: docs/hardware/camera.md)
    cal = BF.fit(cam0, t, board_reference(cam, local, 3, ids=ids))
    remounted = placed(
        nominal(t, cam0.plate_top, cam0.plate_t), d[6:] + [0.05, -0.05, np.degrees(0.05 / 182), 0]
    )  # off and on
    truth = ik.solve(SAG)
    other = ik.reach(SAG, branch=1 - np.asarray(ik.branch))[0]
    truth[5] = other[5]  # leg 5 folded past its toggle (a collapse)
    q = truth - np.array([0, 1, 0, -2, 0, 3]) * BH.TURN  # boot took the wrong whole turns
    q[4] -= math.radians(3.7)  # and leg 4's belt skipped: the crank moved against its motor
    rng = np.random.default_rng(7)
    pose, cov, rms = BH.plate_pose(cal, cam0, ids, pixels(SAG, cam, remounted[ids]) + rng.normal(0, 0.1, (len(ids), 2)))
    reads = BH.legs(ik, pose, q, cov)
    err = np.degrees([r.truth - x for r, x in zip(reads, truth, strict=True)])
    assert np.abs(err).max() < 0.5, err  # deg: every crank's true angle (the fraction, not only the turn; leg 3 is the
    # sensitive one at SAG, sd ~0.09°: 0.37° here, 0.24° max over 6 worlds in the sweep)
    assert [r.turns for r in reads] == [0, 1, 0, -2, 0, 3]
    assert reads[4].slipped and not reads[4].folded and math.degrees(reads[4].frac) == pytest.approx(3.7, abs=0.3)
    assert reads[5].folded and not reads[5].slipped
    assert all(r.sd < math.radians(0.15) for r in reads)
    assert "SLIPPED" in BH.report(reads, pose, rms)


def test_a_reading_on_the_pose0_branch_keeps_it(rig_json):
    ik = CrankIK(rig_json)
    truth = ik.solve(SAG)
    other = ik.reach(SAG, branch=1 - np.asarray(ik.branch))[0]
    q = truth + np.array([0, 2, 0, -1, 0, 0]) * BH.TURN
    reads = BH.legs(ik, SAG, q)
    assert not any(r.folded or r.slipped for r in reads)
    assert np.allclose([r.truth for r in reads], truth) and [r.turns for r in reads] == [0, -2, 0, 1, 0, 0]
    for r, o, x in zip(
        reads, other, q, strict=True
    ):  # flagged where the other branch would explain the reading as well
        f = (o - x) - BH.TURN * np.round((o - x) / BH.TURN)
        assert r.ambiguous == bool(abs(f) < BH.FRAC_OK)


def test_too_few_corners_is_an_error_not_a_pose(rig_json):
    cam0 = Camera(rig_json)
    cal = BF.BoardCal(np.zeros(10), np.zeros(10), 0.0, 24, Target(), True)
    with pytest.raises(ValueError, match="corners seen"):
        BH.plate_pose(cal, cam0, np.arange(5), np.zeros((5, 2)))
