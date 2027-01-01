"""host/cal/stickerfit.py: the plate's stickers fitted from the board's frames as the board's second VisionBoard target (host/cal/geomstore.py
`stickers`: the board's lens and camera, the stickers' own map), with a hidden camera offset the fit does not know and the stickers' sticking and
print scale unknown; then the plate's pose and the cranks' whole turns from the stickers alone; the store's `stickers` section; and one recording
of rendered frames (tests/boardsynth.py) through `frames_of`."""

import json
import math

import cv2
import numpy as np
import pytest

from hw.camera import Camera
from kin.crank import CrankIK
from space.scene import home_pose
from tests import geomdoc
from host.cal import boardhome as BH
from host.cal import geomstore as GS
from host.cal import stickerfit as SF
from host.cal.calibrate import CAM_POSES
from host.cal.calstore import CalStore, Conflict
from host.sense.board import BoardObs, VisionBoard
from host.sense.lens import Lens
from tests.test_vision_markers import AT, sticker_frame
from vision import plate as P
from vision import stickers as S

POSES = [np.asarray(p, float) for p in CAM_POSES]
WIDE = np.array([-20.0, 15.0, 30.0, -6.0, 5.0, -12.0])
HIGH = np.array(
    [8.0, -6.0, 62.0, 4.0, -6.0, 10.0]
)  # (the plate raised past home: where the recovery looks, every rim sticker in view)
ALT = np.r_[0:4, 8:12, 16:20]  # corners of three markers spread round the rim (0°, 156°, 240°)
ADJ = np.arange(8)  # of the two closest (0° and 24°: the worst two)
TURNS = np.array(
    [180.0, -86.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
)  # deg each sticker is turned in the plate (stuck by hand: any angle)
CAM_OFF = np.array(
    [1.5, -2.0, 1.0, 0.4, -0.3, 0.6]
)  # the camera's pose against the rig's (mm, deg): the board's fit knows it, the stickers' fit only through it


def _inview(cam, px, margin=15.0):
    return (px[:, 0] > margin) & (px[:, 0] < cam.w - margin) & (px[:, 1] > margin) & (px[:, 1] < cam.h - margin)


def _doc(rig, camera):
    """A store whose board (sense.board) has this camera, an ideal lens (OpenCV's pixel convention: pixel i centred on i)."""
    cam = Camera(rig)
    vb = VisionBoard(
        rig,
        P.plate_target(),
        Lens(np.array([[cam.f, 0, cam.cx - 0.5], [0, cam.f, cam.cy - 0.5], [0, 0, 1.0]]), np.zeros(5)),
    )
    return json.loads(
        json.dumps(
            geomdoc.sections(vb, {**vb.zeros(), "camera": np.asarray(camera, float)}, np.zeros(66), {"accepted": True})
        )
    )


@pytest.fixture(scope="module")
def world(rig_json):
    """The store's board, and a world the stickers live in that the fit knows nothing of (it knows no place at all): at the rim (AT), the print
    0.2 % big, two stickers stuck on turned (TURNS: by hand, at any angle; the bench's are turned 180°, −86°, ...) and each corner 0.4 mm off."""
    doc = _doc(rig_json, CAM_OFF)
    vb_b, p_b = GS.board(doc, rig_json)
    vb, p = GS.sticker_board(doc, rig_json)
    sq = S.squares(S.STICKERS, AT).reshape(-1, 4, 2)
    c = sq.mean(1, keepdims=True)
    a = np.radians(TURNS)[:, None]
    rot = np.stack(
        [
            np.cos(a) * (sq - c)[..., 0] - np.sin(a) * (sq - c)[..., 1],
            np.sin(a) * (sq - c)[..., 0] + np.cos(a) * (sq - c)[..., 1],
        ],
        -1,
    )
    truth = (c + rot * 1.002).reshape(-1, 2) + np.random.default_rng(50).normal(0, 0.4, (vb.n, 2))
    p_true = {**p, "map": np.column_stack([truth, np.zeros(vb.n)]).ravel()}
    return {
        "cam0": Camera(rig_json),
        "doc": doc,
        "vb_b": vb_b,
        "p_b": p_b,
        "vb": vb,
        "p": p,
        "p_true": p_true,
        "ik": CrankIK(rig_json),
    }


def _frames(w, rng, noise=0.3):
    out, ids_b, all_s = [], np.flatnonzero(w["vb_b"].target.usable()), np.arange(w["vb"].n)
    for pose in POSES:
        sp = w["vb"].predict(pose, w["p_true"], all_s)
        sel = np.flatnonzero(np.repeat(_inview(w["cam0"], sp).reshape(-1, 4).all(1), 4))
        board = w["vb_b"].predict(pose, w["p_b"], ids_b) + rng.normal(0, 0.1, (len(ids_b), 2))
        out.append((ids_b, board, sel, sp[sel] + rng.normal(0, noise, (len(sel), 2))))
    return out


@pytest.fixture(scope="module")
def fit(world):
    return SF.fit(
        world["vb"], world["p"], *SF.board_poses(world["vb_b"], world["p_b"], _frames(world, np.random.default_rng(7)))
    )


def test_the_stickers_are_fitted_from_the_board_and_then_give_the_plates_pose(world, fit):
    w = world
    assert (
        fit.frames == len(POSES) and fit.seen.min() >= 12 and fit.rms < 0.4
    )  # px (0.3 of noise); (the rim's stickers leave the view at oblique poses)
    truth = w["p_true"]["map"].reshape(-1, 3)[:, :2]
    err = np.linalg.norm(fit.map.reshape(-1, 3)[:, :2] - truth, axis=1)
    assert (
        np.sqrt(np.mean(err**2)) < 0.12
    )  # mm: every corner measured from nothing (126 mm out, turned up to 180°) to under 0.12
    first = SF.first_sight(w["vb"], w["p"], *SF.board_poses(w["vb_b"], w["p_b"], _frames(w, np.random.default_rng(7))))
    assert (
        np.abs(first - truth).max() < 3.0
    )  # mm: where the least squares starts (one still's homography), not where it ends
    assert (
        fit.sd.max() < 0.05 and abs(fit.side.mean() - S.STICKERS.side * 1.002) < 0.15
    )  # the print's scale is read off
    assert (
        np.abs((fit.angle - TURNS + 180) % 360 - 180).max() < 5.0
    )  # deg: each turn read off (0.4 mm per corner at 8.5 mm out: 1σ ~1.3°)
    fitted = {**w["p"], "map": fit.map}
    rng, ids = np.random.default_rng(8), np.arange(w["vb"].n)
    for pose in (
        home_pose(),
        WIDE,
        HIGH,
    ):  # what it is for: the pose from the stickers alone, the board off (where the recovery looks: all six in view)
        obs = BoardObs(ids, w["vb"].predict(pose, w["p_true"], ids) + rng.normal(0, 0.3, (len(ids), 2)))
        got, cov = w["vb"].estimate(obs, fitted)
        assert np.abs(got[:3] - pose[:3]).max() < 0.2 and np.abs(got[3:] - pose[3:]).max() < 0.12, got - pose  # mm, deg
        assert np.sqrt(np.diag(cov))[:3].max() < 0.2


@pytest.mark.parametrize("pose", [home_pose(), WIDE, HIGH])
@pytest.mark.parametrize("corners", [ALT, ADJ], ids=["three-markers", "two-markers"])
def test_two_or_three_markers_still_read_every_cranks_whole_turn(world, fit, pose, corners):
    """The bench's tilts leave two markers in view at the worst: not a fine pose, but the crank angle's whole turn is 11.25° wide, `legs` reads it
    at the plate's coarse pose, and the σ it reports is the honest one (the error is within 4 of them)."""
    w = world
    sp = w["vb"].predict(pose, w["p_true"], np.arange(w["vb"].n)) + np.random.default_rng(9).normal(
        0, 0.3, (w["vb"].n, 2)
    )
    ok = np.flatnonzero(np.repeat(_inview(w["cam0"], sp).reshape(-1, 4).all(1), 4))
    sel = np.intersect1d(corners, ok)
    assert len(sel) == len(corners)  # (the premise: just these markers, all of them in view)
    got, cov = w["vb"].estimate(BoardObs(sel, sp[sel]), {**w["p"], "map": fit.map})
    truth = w["ik"].solve(pose)
    q = truth - np.array([0, 1, 0, -2, 0, 3]) * BH.TURN
    reads = BH.legs(w["ik"], got, q, cov, tol=BH.CAD_TOL, fold_past=BH.FOLD_K * BH.CAD_TOL)
    assert [r.turns for r in reads] == [0, 1, 0, -2, 0, 3]
    for r, x in zip(reads, truth, strict=True):
        assert abs(r.truth - x) < 4 * r.sd + math.radians(0.2) and abs(r.truth - x) < BH.TURN / 2 * 0.7, (
            math.degrees(r.truth - x),
            math.degrees(r.sd),
        )


def test_the_fit_is_refused_what_it_cannot_trust(world):
    w = world
    frames = _frames(w, np.random.default_rng(7))

    def fit_of(fr):
        return SF.fit(w["vb"], w["p"], *SF.board_poses(w["vb_b"], w["p_b"], fr))

    with pytest.raises(ValueError, match="no frame"):
        fit_of(
            [(i, p + np.random.default_rng(3).normal(0, 5.0, p.shape), s, q) for i, p, s, q in frames]
        )  # the board 5 px off: no pose to take
    with pytest.raises(ValueError, match="no frame"):
        fit_of([(i, p, np.zeros(0, int), np.zeros((0, 2))) for i, p, _, _ in frames])  # no sticker in any
    with pytest.raises(ValueError, match="seen in 5 frames"):
        fit_of(frames[:5])  # a corner has two unknowns: it wants poses that differ, not a handful


def test_the_fit_is_stored_by_its_own_actor_and_read_back_as_the_stickers_map(world, fit, rig_json, tmp_path):
    w = world
    sec = fit.section(json.loads(json.dumps(GS.target_json(S.STICKERS))), ["rec-a"], "2026-12-14T00:00:00+00:00")
    assert sec["target"] == {
        "ids": list(S.STICKER_IDS),
        "side": S.STICKER_SIDE,
        "surface": "under",
        "dictionary": S.STICKERS.dictionary,
    }  # no layout
    store = CalStore(tmp_path / "calibration.json")
    store.update("adopt", "a board calibration", lambda d: d.update(w["doc"]), create=True)
    with pytest.raises(ValueError, match="not yet fitted"):
        GS.stickers(
            store.read(), rig_json
        )  # before the board has measured them the stickers place nothing (no fallback to a layout)
    store.update(SF.ACTOR, "stickers", lambda d: d.__setitem__("stickers", sec))
    _, p = GS.stickers(store.read(), rig_json)
    assert np.allclose(p["map"], fit.map, atol=1e-4) and np.allclose(
        p["camera"], CAM_OFF
    )  # the map from the store, the camera from the board
    with pytest.raises(ValueError, match="may not change"):
        store.update(SF.ACTOR, "not its own", lambda d: d.__setitem__("zero", [0.0] * 6))  # its own section only
    other = {**sec, "target": {**sec["target"], "side": sec["target"]["side"] + 1.0}}
    with pytest.raises(ValueError, match="other stickers"):
        GS.stickers({**store.read(), "stickers": other}, rig_json)  # a map for another print is not this one's
    assert "id 168" in fit.report(S.STICKERS.ids, S.STICKERS.side) and f"{len(POSES)} frames" in fit.report(
        S.STICKERS.ids, S.STICKERS.side
    )


def test_a_recording_of_frames_is_read_and_fits_the_stickers_where_they_were_printed(tmp_path, rig_json):
    """host/calrun/boardcal.py's recordings (rows.jsonl and a PNG a row) read by `frames_of`: stickers rendered at twelve poses with the board's
    corners as the row's pixels (raw OpenCV pixels). The camera is the rig's, so the fit must come back where they were rendered (AT)."""
    cam0, m = Camera(rig_json), S.STICKERS
    doc = _doc(rig_json, np.zeros(6))
    vb_b, p_b = GS.board(doc, rig_json)
    vb, p = GS.sticker_board(doc, rig_json)
    ids = np.flatnonzero(vb_b.target.usable())
    rows = []
    for k, pose in enumerate(POSES[::2]):
        img, _ = sticker_frame(cam0, m, pose, k)
        cv2.imwrite(str(tmp_path / f"f{k}.png"), img)
        rows.append(
            {
                "k": k,
                "mono": float(k),
                "t": float(k),
                "wall": float(k),
                "ids": ids.tolist(),
                "px": vb_b.predict(pose, p_b, ids).tolist(),
                "img": f"f{k}.png",
            }
        )
    rows.append(
        {"k": 99, "mono": 99.0, "t": 99.0, "wall": 99.0, "ids": [], "px": [], "img": "f0.png"}
    )  # a row with no board: not a reference
    rows.append(
        {
            "k": 100,
            "mono": 100.0,
            "t": 100.0,
            "wall": 100.0,
            "ids": ids.tolist(),
            "px": [[0.0, 0.0]] * len(ids),
            "img": None,
        }
    )  # no image kept
    (tmp_path / "rows.jsonl").write_text("\n".join(json.dumps(r) for r in rows))
    frames = SF.frames_of(tmp_path, m)
    assert len(frames) == 12
    for (_, _, sel, _), pose in zip(
        frames, POSES[::2], strict=True
    ):  # every sticker well in view is read, none outside it
        px = sticker_frame(cam0, m, pose)[1]
        inside, clear = (
            set(np.flatnonzero(np.repeat(_inview(cam0, px, e).reshape(len(m.ids), 4).all(1), 4)).tolist())
            for e in (0.0, 15.0)
        )
        assert clear <= set(sel.tolist()) <= inside and len(sel) >= 8, pose
    got = SF.fit(vb, p, *SF.board_poses(vb_b, p_b, frames))
    assert np.abs(got.map.reshape(-1, 3)[:, :2] - S.squares(m, AT)).max() < 0.15 and got.rms < 0.6  # mm, px


def test_a_refused_write_says_its_own_cure():
    """A hub holding the serial port is not a moved rev: running again hits the same refusal, the hub's job (cal fit stickers) is the way."""
    assert "run again" in SF.conflict_words(Conflict("moved", "rev"))
    held = SF.conflict_words(Conflict("calibration write refused: the serial port is held by x pid 1", "held"))
    assert "cal fit stickers" in held and "run again" not in held and "pid 1" in held
    assert SF.conflict_words(Conflict("lock taken", "locked")) == "lock taken"
