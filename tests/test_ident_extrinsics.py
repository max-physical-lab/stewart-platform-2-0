"""host/cal/extrinsics.py with a hidden camera offset (docs/bringup.md §4): the under-plate camera from the marker pattern at
the homing poses, the rim cameras from a jig. Pixel geometry only (no plant): lane, because the camera model loads mujoco."""

import numpy as np
import pytest

from hw.camera import Camera
from plant.cameras import preset
from host.cal import extrinsics as X
from host.cal.calibrate import CAM_POSES
from host.sense.marker import MARKS, pixels

POSES = list(CAM_POSES)  # the plate where bringup §2 holds and the spread put it


@pytest.mark.parametrize(
    "seed, mm, deg, df, pp",
    [
        (0, 1.0, 0.5, 0.002, (0, 0)),
        (1, 3.0, 1.0, 0.005, (0, 0)),
        (2, 5.0, 2.0, -0.008, (5, -4)),
        (3, 3.0, 2.0, 0.01, (-8, 6)),
    ],
)
def test_the_under_plate_camera_is_found_from_the_markers_at_the_homing_poses(seed, mm, deg, df, pp, rig_json):
    rng = np.random.default_rng(seed)
    cam0 = Camera(rig_json)
    hidden = np.r_[rng.normal(0, mm / np.sqrt(3), 3), rng.normal(0, deg / np.sqrt(3), 3), df]
    truth = X.moved(cam0, np.r_[hidden, pp])  # (the principal point off the sensor's centre by pp px)
    # the plate stands where bringup §2 left it (0.07 mm / 0.01° rms), the pixels are a hold's mean (0.3 px / √100)
    poses = [np.asarray(p, float) + np.r_[rng.normal(0, 0.1, 3), rng.normal(0, 0.01, 3)] for p in POSES]
    obs = [(p, pixels(q, truth) + rng.normal(0, 0.03, (len(MARKS), 2))) for p, q in zip(POSES, poses, strict=True)]
    before = X.plate_error(truth, cam0)
    d, cov, rms = X.solve(cam0, obs, sd_px=0.03)
    after = X.plate_error(truth, X.moved(cam0, d))
    assert before["rms"] > 0.5 * mm  # the offset matters
    assert after["rms"] < 0.2 and after["max"] < 0.5, (before, after, d, hidden)  # mm on the plate (Catch: 0.25 mm)
    assert X.plate_error(truth, X.moved(cam0, d), height=60)["rms"] < 0.25  # and at a ball's height
    assert rms < 0.6  # px (the plate-pose noise, 0.1 mm ≈ 0.3 px, is most of it)


@pytest.mark.parametrize("seed, mm, deg", [(0, 1.0, 0.5), (1, 3.0, 1.0), (2, 5.0, 2.0)])
def test_a_rim_camera_is_found_from_a_jig_on_the_plate(seed, mm, deg):
    rng = np.random.default_rng(seed)
    cams = preset("ext3").cams
    jig = np.array(
        [[x, y, z] for x in (-60.0, 60.0) for y in (-60.0, 60.0) for z in (150.0, 250.0, 350.0)]
    )  # plate frame, mm
    volume = np.array([[x, y, z] for x in (-100.0, 0.0, 100.0) for y in (-100.0, 0.0, 100.0) for z in (200.0, 400.0)])
    for cam in cams:
        hidden = np.r_[rng.normal(0, mm / np.sqrt(3), 3), rng.normal(0, deg / np.sqrt(3), 3)]
        truth = X.moved_ext(cam, hidden)
        visible = truth.in_view(jig, 20.0)
        px = truth.project(jig[visible])[0] + rng.normal(
            0, 0.1, (visible.sum(), 2)
        )  # a still jig: the mean of many frames
        d, cov, rms = X.solve_ext(cam, jig[visible] + rng.normal(0, 0.2, (visible.sum(), 3)), px, sd_px=0.1)
        before, after = X.ray_error(truth, cam, volume), X.ray_error(truth, X.moved_ext(cam, d), volume)
        assert visible.sum() >= 6
        assert after["rms"] < 1.0 and after["rms"] < 0.5 * before["rms"], (before, after)


@pytest.mark.parametrize("seed, mm, deg, df", [(0, 3.0, 1.0, 0.005)])
def test_the_camera_is_found_in_the_sim_from_the_plate_standing_at_the_homing_poses(seed, mm, deg, df, rig_json):
    """End to end on the simulated machine: the marker camera has a hidden offset, the host takes the plate through the
    homing poses (zero error calibrated away), the pixels of each hold fit the camera."""
    from ident import sim

    rng = np.random.default_rng(seed)
    cam0 = Camera(rig_json)
    hidden = np.r_[rng.normal(0, mm / np.sqrt(3), 3), rng.normal(0, deg / np.sqrt(3), 3), df]
    obs, _, _ = sim.hold_markers(sim.World(seed=seed, cam=hidden), POSES)
    d, cov, rms = X.solve(cam0, obs)
    before, after = X.plate_error(X.moved(cam0, hidden), cam0), X.plate_error(X.moved(cam0, hidden), X.moved(cam0, d))
    assert before["rms"] > 1.0
    assert after["rms"] < 0.3 and after["max"] < 0.6, (before, after, d, hidden)
    assert rms < 0.6, rms


def test_the_pose_set_is_24_distinct_poses_and_the_camera_keeps_its_sensor(rig_json):
    assert len(POSES) == 24 and len({tuple(np.round(p, 6)) for p in POSES}) == 24
    cam0 = Camera(rig_json)
    c = X.moved(cam0, np.r_[np.zeros(7), 5.0, -3.0])
    assert (c.w, c.h) == (cam0.w, cam0.h)  # the principal point moves the pixels, not the sensor
    assert c.in_image(np.array([cam0.w - 1.0, 1.0]))
    px = cam0.project(cam0.center + np.array([10.0, 5.0, cam0.plate_top]), np.eye(3))
    assert c.project(cam0.center + np.array([10.0, 5.0, cam0.plate_top]), np.eye(3)) == pytest.approx(
        px + [5.0, -3.0], abs=1e-9
    )
    with pytest.raises(ValueError):
        X.moved(cam0, np.zeros(8))
