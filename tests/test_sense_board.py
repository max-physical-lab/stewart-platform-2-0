"""host/sense/: the lens block maps raw <-> model pixels both ways; VisionBoard predicts a still and finds the pose back from it;
a corner's map entry moves that corner's residuals only (the sparsity the identification relies on)."""

import numpy as np

from host.sense.board import BoardObs, VisionBoard
from host.sense.lens import Lens
from hw.camera import Camera
from vision.target import Target


def _lens(cam):
    return Lens(
        np.array([[cam.f * 1.01, 0, cam.cx + 4], [0, cam.f * 1.008, cam.cy - 3], [0, 0, 1.0]]),
        np.array([0.05, 0.03, 0.002, -0.004, -0.05]),
    )


def test_lens_round_trip_through_its_distortion(rig_json):
    cam = Camera(rig_json)
    ln = _lens(cam).corrected([0.002, -0.001, 1.5, 0.5, 0.01, 0, 0, 0, 0])
    px = np.random.default_rng(1).uniform([60, 60], [1220, 900], (200, 2))
    assert np.abs(ln.to_model(ln.to_raw(px, cam), cam) - px).max() < 1e-6


def test_a_still_gives_its_pose_back_and_the_map_is_local(rig_json):
    cam = Camera(rig_json)
    vb = VisionBoard(rig_json, Target(), _lens(cam))
    rng = np.random.default_rng(2)
    p = {
        **vb.zeros(),
        "camera": rng.normal(0, [1, 1, 1, 0.3, 0.3, 0.3]),
        "map": rng.normal(0, 0.3, 3 * vb.n),
        "place": [1.0, -0.5, 0.4],
    }
    pose = np.array([12.0, -8.0, 45.0, 6.0, -4.0, 10.0])
    ids = np.arange(vb.n)
    obs = BoardObs(ids, vb.predict(pose, p, ids))
    got, _ = vb.estimate(obs, p)
    assert np.abs(got - pose).max() < 1e-6, got - pose
    t = vb.touch("map", obs)
    assert t.sum() == 2 * 3 * vb.n and t[:2, :3].all() and not t[:2, 3:].any()
    p2 = {**p, "map": p["map"].copy()}
    p2["map"][3 * 5 + 2] += 0.1  # corner 5 lifted 0.1 mm: only its two residuals move
    moved = np.abs(vb.residual(pose, p2, obs) - vb.residual(pose, p, obs)) > 0
    assert set(np.flatnonzero(moved)) <= {10, 11} and moved.any()
