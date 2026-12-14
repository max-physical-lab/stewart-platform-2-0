"""host/cal/stickerfit.py: the plate's stickers fitted from the board's frames (a hidden camera offset, the board's placement and the stickers' own
sticking and print scale, all unknown to the fit), then the plate's pose and the cranks' whole turns from the stickers alone. Pixels through the rig's
camera model (tests/test_ident_board.py's world), and one recording of rendered frames (vision/boardsynth.py) through `frames_of`."""

import json
import math

import cv2
import numpy as np
import pytest

from hw.camera import Camera
from kin.crank import CrankIK
from space.scene import home_pose
from host.cal import boardfit as BF
from host.cal import boardhome as BH
from host.cal import stickerfit as SF
from host.cal.calibrate import CAM_POSES
from host.sense.geometry import moved
from host.sense.marker import pixels
from tests.test_ident_board import board_reference, board_world
from tests.test_vision_markers import sticker_frame
from vision import plate as P
from vision import stickers as S
from vision.intrinsics import Intrinsics
from vision.target import Markers, nominal

POSES = [np.asarray(p, float) for p in CAM_POSES]
WIDE = np.array([-20.0, 15.0, 30.0, -6.0, 5.0, -12.0])
HIGH = np.array([8.0, -6.0, 62.0, 4.0, -6.0, 10.0])  # (the plate raised past home: where the recovery looks, every rim sticker in view)
ALT = np.r_[0:4, 8:12, 16:20]  # corners of three markers spread round the rim (0°, 156°, 240°)
ADJ = np.arange(8)  # of the two closest (0° and 24°: the worst two)


def _inview(cam, px, margin=15.0):
    return (px[:, 0] > margin) & (px[:, 0] < cam.w - margin) & (px[:, 1] > margin) & (px[:, 1] < cam.h - margin)


@pytest.fixture(scope="module")
def world(rig_json):
    """The board's calibration from a session of reference poses, and a world the stickers live in that the fit knows nothing of: the print 0.2 % big
    and each corner stuck 0.4 mm off its design."""
    cam0, t, m = Camera(rig_json), P.plate_target(), S.STICKERS
    d, cam_b, local = board_world(cam0, t, 0)
    ids = np.flatnonzero(t.usable())
    cal = BF.fit(cam0, t, board_reference(cam_b, local, 0, ids=ids))
    truth = m.design_corners() * 1.002 + np.random.default_rng(50).normal(0, 0.4, (24, 2))
    z = float(nominal(m, cam0.plate_top, cam0.plate_t)[0, 2])
    return {
        "cam0": cam0,
        "m": m,
        "cal": cal,
        "ids": ids,
        "local": local,
        "cam_b": cam_b,
        "cam_s": moved(BF.lens(cam0, m, True), [*d[:6], 0.0]),  # stickers lie under the plate: the cover only is crossed
        "truth": truth,
        "truth3": np.column_stack([truth, np.full(24, z)]),
        "ik": CrankIK(rig_json),
    }


def _frames(w, rng, noise=0.3):
    out = []
    for p in POSES:
        sp = pixels(p, w["cam_s"], w["truth3"])
        sel = np.flatnonzero(np.repeat(_inview(w["cam0"], sp).reshape(6, 4).all(1), 4))
        board = pixels(p, w["cam_b"], w["local"][w["ids"]]) + rng.normal(0, 0.1, (len(w["ids"]), 2))
        out.append((w["ids"], board, sel, sp[sel] + rng.normal(0, noise, (len(sel), 2))))
    return out


@pytest.fixture(scope="module")
def fit(world):
    return SF.fit_markers(world["cal"], world["cam0"], world["m"], _frames(world, np.random.default_rng(7)))


def test_the_stickers_are_fitted_from_the_board_and_then_give_the_plates_pose(world, fit):
    w = world
    assert (
        fit.frames == 24 and fit.seen.min() >= 12 and fit.rms < 0.4
    )  # px (0.3 of noise); (the rim's stickers leave the view at the oblique board poses: 16–24 of 24)
    err, design = np.linalg.norm(fit.markers.corners() - w["truth"], axis=1), np.linalg.norm(w["m"].design_corners() - w["truth"], axis=1)
    assert (
        np.sqrt(np.mean(err**2)) < 0.12 < 0.4 < np.sqrt(np.mean(design**2))
    )  # mm: from 0.6 off the design to 0.08 (a rigid share is the board's placement's: 0.05)
    assert fit.sd.max() < 0.05 and (fit.shift > 0.2).any() and abs(fit.side.mean() - 12.0 * 1.002) < 0.15  # the print's scale is read off
    fitted, designed = SF.sticker_cal(w["cal"], fit.markers), SF.sticker_cal(w["cal"], w["m"])
    rng = np.random.default_rng(8)
    for pose in (home_pose(), WIDE, HIGH):  # what it is for: the pose from the stickers alone, the board off (where the recovery looks: all six in view)
        sp = pixels(pose, w["cam_s"], w["truth3"]) + rng.normal(0, 0.3, (24, 2))
        ids = np.arange(24)
        got, cov, rms = BH.plate_pose(fitted, w["cam0"], ids, sp, min_corners=8)
        bad, _, _ = BH.plate_pose(designed, w["cam0"], ids, sp, min_corners=8)  # the same frame read with the layout as printed
        assert np.abs(got[:3] - pose[:3]).max() < 0.2 and np.abs(got[3:] - pose[3:]).max() < 0.12, got - pose  # mm, deg (bench: 0.03–0.10, 0.03–0.06)
        assert np.abs(bad[:3] - pose[:3]).max() > 2 * np.abs(got[:3] - pose[:3]).max() and rms < 0.5  # (the fit is worth having)
        assert np.sqrt(np.diag(cov))[:3].max() < 0.2


@pytest.mark.parametrize("pose", [home_pose(), WIDE, HIGH])
@pytest.mark.parametrize("corners", [ALT, ADJ], ids=["three-markers", "two-markers"])
def test_two_or_three_markers_still_read_every_cranks_whole_turn(world, fit, pose, corners):
    """The bench's tilts leave two markers in view at the worst: not a fine pose (1 mm in depth, 0.6° across the pair's line; at a sunk, tilted plate the
    crank's error is up to 4° 1σ), but the crank angle's whole turn is 11.25° wide, `legs` reads it at the plate's coarse pose, and the σ it reports
    is the honest one (the error is within 4 of them). At the poses the recovery looks from (home, raised): a sunk plate hides the rim's stickers."""
    w = world
    sp = pixels(pose, w["cam_s"], w["truth3"]) + np.random.default_rng(9).normal(0, 0.3, (24, 2))
    ok = np.flatnonzero(np.repeat(_inview(w["cam0"], sp).reshape(6, 4).all(1), 4))
    sel = np.intersect1d(corners, ok)
    assert len(sel) == len(corners)  # (the premise: just these markers, all of them in view)
    got, cov, _ = BH.plate_pose(SF.sticker_cal(w["cal"], fit.markers), w["cam0"], sel, sp[sel], min_corners=8)
    truth = w["ik"].solve(pose)
    q = truth - np.array([0, 1, 0, -2, 0, 3]) * BH.TURN
    reads = BH.legs(w["ik"], got, q, cov, tol=BH.CAD_TOL, fold_past=BH.FOLD_K * BH.CAD_TOL)
    assert [r.turns for r in reads] == [0, 1, 0, -2, 0, 3]
    for r, x in zip(reads, truth, strict=True):
        assert abs(r.truth - x) < 4 * r.sd + math.radians(0.2) and abs(r.truth - x) < BH.TURN / 2 * 0.7, (math.degrees(r.truth - x), math.degrees(r.sd))


def test_the_fit_is_refused_what_it_cannot_trust(world):
    w = world
    frames = _frames(w, np.random.default_rng(7))
    with pytest.raises(ValueError, match="no frame"):
        SF.fit_markers(
            w["cal"], w["cam0"], w["m"], [(i, p + np.random.default_rng(3).normal(0, 5.0, p.shape), s, q) for i, p, s, q in frames]
        )  # the board's corners 5 px off: no pose to take the stickers by
    with pytest.raises(ValueError, match="no frame"):
        SF.fit_markers(w["cal"], w["cam0"], w["m"], [(i, p, np.zeros(0, int), np.zeros((0, 2))) for i, p, _, _ in frames])  # no sticker in any
    with pytest.raises(ValueError, match="seen in 5 frames"):
        SF.fit_markers(w["cal"], w["cam0"], w["m"], frames[:5])  # a corner has two unknowns: it wants poses that differ, not a handful


def test_a_fit_is_written_and_read_back(fit):
    back = json.loads(json.dumps(fit.to_json()))
    assert Markers(**back["markers"]) == fit.markers and back["frames"] == 24 and len(back["sd_mm"]) == 24
    assert "id 168" in fit.report() and "24 frames" in fit.report()


def test_a_recording_of_frames_is_read_and_fits_the_stickers_where_they_were_printed(tmp_path, rig_json):
    """host/calrun/boardcal.py's recordings (rows.jsonl and a PNG a row) read by `frames_of`: stickers rendered at twelve poses with the board's corners
    as the row's pixels (raw OpenCV pixels, the lens ideal here). The calibration is the nominal one, so the fit must come back at the design."""
    cam0, t, m = Camera(rig_json), P.plate_target(), S.STICKERS
    cal = BF.BoardCal(np.zeros(10), None, 0.0, 24, t, True)
    ids, local, cam = np.flatnonzero(t.usable()), cal.local(cam0), cal.camera(cam0)
    intr = Intrinsics(np.array([[cam0.f, 0, cam0.cx - 0.5], [0, cam0.f, cam0.cy - 0.5], [0, 0, 1.0]]), np.zeros(5), (cam0.w, cam0.h), 0.0, 1, True)
    rows = []
    for k, p in enumerate(POSES[::2]):
        img, _ = sticker_frame(cam0, m, p, k)
        cv2.imwrite(str(tmp_path / f"f{k}.png"), img)
        rows.append(
            {
                "k": k,
                "mono": float(k),
                "t": float(k),
                "wall": float(k),
                "ids": ids.tolist(),
                "px": (pixels(p, cam, local[ids]) - 0.5).tolist(),
                "img": f"f{k}.png",
            }
        )
    rows.append({"k": 99, "mono": 99.0, "t": 99.0, "wall": 99.0, "ids": [], "px": [], "img": "f0.png"})  # a row with no board: not a reference
    rows.append({"k": 100, "mono": 100.0, "t": 100.0, "wall": 100.0, "ids": ids.tolist(), "px": [[0.0, 0.0]] * len(ids), "img": None})  # no image kept
    (tmp_path / "rows.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    frames = SF.frames_of(tmp_path, cam0, intr, m)
    assert len(frames) == 12
    for (_, _, sel, _), p in zip(frames, POSES[::2], strict=True):  # every sticker well in view is read, none outside it
        px = sticker_frame(cam0, m, p)[1]
        inside, clear = (set(np.flatnonzero(np.repeat(_inview(cam0, px, e).reshape(6, 4).all(1), 4)).tolist()) for e in (0.0, 15.0))
        assert clear <= set(sel.tolist()) <= inside and len(sel) >= 8, p
    got = SF.fit_markers(cal, cam0, m, frames, sd_px=0.3)
    assert np.abs(got.markers.corners() - m.design_corners()).max() < 0.15 and got.rms < 0.6  # mm, px
