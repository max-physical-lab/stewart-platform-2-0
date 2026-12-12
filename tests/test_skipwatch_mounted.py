"""host/calrun/skipwatch.py Model.from_store: a store whose board model is the old board's still judges the mounted board (its camera and lens kept,
the board on its screws at one of the plate's three flats): the flat is the one whose pixels fit, and the crank errors are recovered.
Without it a new board locked Enable (the zero check's judge refused every frame: "the stored board has 88 corners", 12-05)."""

from dataclasses import asdict

import numpy as np
import pytest

from host.calrun import skipwatch as SW
from host.sense.marker import BOARD, pixels
from hw.camera import Camera
from vision.target import PAPER_BOARD


def _doc(rig_json):
    cam = Camera(rig_json)
    lens = {
        "K": [[cam.f, 0, cam.cx - 0.5], [0, cam.f, cam.cy - 0.5], [0, 0, 1.0]],
        "dist": [0.0] * 5,
        "size": [cam.w, cam.h],
        "rms": 0.6,
        "views": 40,
        "through_cover": True,
    }
    model = {"cam": [0.0] * 6, "board": [0.0, 0.0, -120.0, 0.0], "rod_mm": [0.0] * 6, "rms_px": 0.6, "stills": 38, "target": asdict(PAPER_BOARD)}
    return {"lens": lens, "board": {"model": model}}


@pytest.mark.parametrize("flat", [0, 1, 2])
def test_the_mounted_board_is_judged_on_the_flat_that_fits(rig_json, flat):
    doc = _doc(rig_json)
    m = SW.Model.from_store(doc, rig_json)
    assert m.flats is not None and len(m.flats) == 3
    truth = m.flats[flat]
    q = np.radians([-10.0, 2.0, -15.0, 3.0, -2.0, 1.0])
    e = np.radians([1.5, -0.8, 0.0, 2.0, -3.0, 0.5])  # each crank's true − read
    pose = truth.ik.forward(q + e)
    ids = np.flatnonzero(BOARD.usable())
    px = pixels(pose, truth.cam, truth.L[ids])
    ok = (px[:, 0] > 5) & (px[:, 0] < truth.cam0.w - 5) & (px[:, 1] > 5) & (px[:, 1] < truth.cam0.h - 5)
    got, rms, _ = m.judge(q, ids[ok], px[ok] - 0.5)
    assert rms < 0.05 and np.allclose(got, np.degrees(e), atol=0.02)


@pytest.mark.parametrize("flat", [0, 1, 2])
def test_a_still_of_legs_with_no_read_gives_the_plate_pose_from_its_corners(rig_json, flat):
    """A leg the G474 refused has no crank angle: the still's pose is still the plate's (the whole-turn recovery reads it), not a turned flat's."""
    m = SW.Model.from_store(_doc(rig_json), rig_json)
    assert m.flats is not None
    truth = m.flats[flat]
    pose = truth.ik.forward(np.radians([-10.0, 2.0, -15.0, 3.0, -2.0, 1.0]))
    ids = np.flatnonzero(BOARD.usable())
    px = pixels(pose, truth.cam, truth.L[ids])
    ok = (px[:, 0] > 5) & (px[:, 0] < truth.cam0.w - 5) & (px[:, 1] > 5) & (px[:, 1] < truth.cam0.h - 5)
    e, rms, seen = m.judge(np.full(6, np.nan), ids[ok], px[ok] - 0.5)
    assert np.isnan(e).all() and rms < 0.05 and seen is not None and np.allclose(seen, pose, atol=0.05)


def test_the_stores_own_board_keeps_its_fitted_model(rig_json):
    doc = _doc(rig_json)
    doc["board"]["model"]["target"] = asdict(BOARD)
    assert SW.Model.from_store(doc, rig_json).flats is None


def test_corners_that_place_the_plate_where_no_leg_reaches_give_no_pose(rig_json):
    """The reach check of `camera_pose` (a flat the board is not on reads as a plate turned away): the corners of a plate the legs cannot
    reach are refused, not handed on as the plate's pose."""
    m = SW.Model.from_store(_doc(rig_json), rig_json)
    assert m.flats is not None
    truth = m.flats[0]
    pose = truth.ik.forward(np.radians([-10.0, 2.0, -15.0, 3.0, -2.0, 1.0])) + np.array(
        [0.0, 0.0, 0.0, 0.0, 0.0, 120.0]
    )  # (a plate turned a flat's 120° about its axis)
    assert not truth.ik.reach(pose)[1].all()  # (the premise: the legs cannot reach it)
    ids = np.flatnonzero(BOARD.usable())
    px = pixels(pose, truth.cam, truth.L[ids])
    ok = (px[:, 0] > 5) & (px[:, 0] < truth.cam0.w - 5) & (px[:, 1] > 5) & (px[:, 1] < truth.cam0.h - 5)
    assert ok.sum() >= 12
    with pytest.raises(ValueError, match="no leg reaches"):
        truth.camera_pose(ids[ok], px[ok] - 0.5)


def test_camera_pose_gives_the_pose_the_corners_show_and_their_rms(rig_json):
    """The pose from the corners alone (one Gauss-Newton: host/sense/marker.py pose_from_pixels): noise-free pixels give the truth to well under a
    micron (2026-12-13 measured against the separate solver this replaced: within 6e-7 mm/deg up to 1 px of noise), and the rms is the noise's."""
    flats = SW.Model.from_store(_doc(rig_json), rig_json).flats
    assert flats is not None
    m = flats[0]
    ids = np.flatnonzero(BOARD.usable())
    truth = np.array([3.0, -2.0, -4.0, 2.0, -1.5, 0.5])
    px = pixels(truth, m.cam, m.L[ids])
    ok = (px[:, 0] > 5) & (px[:, 0] < m.cam0.w - 5) & (px[:, 1] > 5) & (px[:, 1] < m.cam0.h - 5)
    pose, rms = m.camera_pose(ids[ok], px[ok] - 0.5)
    assert np.allclose(pose, truth, atol=1e-4) and rms < 0.05
    noisy = px[ok] + np.random.default_rng(1).normal(0, 0.3, px[ok].shape)
    pose, rms = m.camera_pose(ids[ok], noisy - 0.5)
    assert np.allclose(pose, truth, atol=0.2) and rms == pytest.approx(0.3, abs=0.05)
