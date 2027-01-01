"""#1030: the judge places the plate by its stickers when the board is off (host/cal/geomjudge.py target), so every crank's whole turn is read
with no board on the plate. The acceptance case is the IMU's blind spot: three alternating legs a whole tooth off leave the plate's tilt at 0.00°
(only z and yaw move), and the camera must name exactly those three legs. The stickers' map is the bench's six (stick-1035's dry-run fit, rounded:
each sticker's centre at 123–127 mm, as printed, unturned); their corners are the stickers' VisionBoard's own projection plus pixel noise."""

import json

import numpy as np
import pytest

from tests import geomdoc
from host.cal import geomstore as GS
from host.cal.geomjudge import GeomModel
from host.cal.stills import MIN_IDS, stills
from host.calrun import zerocheck
from host.camera.visionwork import VisionWork
from host.sense import NotPlaceable
from host.sense.board import VisionBoard
from host.sense.lens import Lens
from hw.camera import Camera
from kin.crank import CrankIK
from space.scene import home_pose
from vision.plate import PLATE_TARGET
from vision.stickers import STICKER_SIDE, STICKERS

TURN_DEG = zerocheck.TURN_DEG
NOISE_PX = 0.3
CENTRES = [
    (126.4, -7.1),
    (115.9, 44.7),
    (-112.9, 48.8),
    (-123.4, -9.8),
    (-65.1, -106.8),
    (67.6, -106.7),
    (60.0, 65.0),
    (-60.0, 65.0),
    (-75.0, -45.0),
    (75.0, -45.0),
]  # mm, six surveyed centers with four synthetic additions
UP = np.array([0.0, 0.0, 30.0, 0.0, 0.0, 0.0])  # the look pose's lift: every sticker in view


def _map() -> np.ndarray:
    h = STICKER_SIDE / 2
    sq = np.array([[-h, h], [h, h], [h, -h], [-h, -h]])  # (the marker's corners as printed: top-left, clockwise)
    return np.concatenate([np.column_stack([sq + c, np.zeros(4)]) for c in CENTRES]).ravel()


@pytest.fixture(scope="module")
def docs(rig_json):
    cam = Camera(rig_json)
    vb = VisionBoard(
        rig_json, PLATE_TARGET, Lens(np.array([[cam.f, 0, cam.cx], [0, cam.f, cam.cy], [0, 0, 1.0]]), np.zeros(5))
    )
    board_only = json.loads(json.dumps(geomdoc.sections(vb, vb.zeros(), np.zeros(66), {"accepted": True}, np.zeros(6))))
    stickers = {"target": GS.target_json(STICKERS), "map": _map().round(4).tolist()}
    return cam, board_only, json.loads(json.dumps({**board_only, "stickers": stickers}))


def _seen(rig_json, doc, cam, pose, seed=0):
    """The stickers' corners in view at `pose` (ids 4·m + c, raw px with noise)."""
    vb, p = GS.stickers(doc, rig_json)
    ids = np.arange(vb.n)
    px = vb.predict(pose, p, ids)
    keep = np.array([cam.in_image(x) for x in px])
    return ids[keep], px[keep] + np.random.default_rng(seed).normal(0.0, NOISE_PX, px[keep].shape)


@pytest.mark.parametrize("legs", [(0, 2, 4), (1, 3, 5)])
@pytest.mark.parametrize("sign", [1, -1])
def test_three_alternating_legs_a_tooth_off_are_named_by_the_stickers_with_the_board_off(rig_json, docs, legs, sign):
    cam, _, doc = docs
    pose, ik, model = home_pose() + UP, CrankIK(rig_json), GeomModel(doc, rig_json)
    q = ik.reach(pose)[0]
    sids, spx = _seen(rig_json, doc, cam, pose)
    assert len(sids) >= MIN_IDS, f"{len(sids)} sticker corners in view at the look pose"
    turns = np.zeros(6)
    turns[list(legs)] = sign * np.radians(TURN_DEG)
    e, rms, seen = model.judge(q - turns, np.zeros(0, int), np.zeros((0, 2)), sids, spx)
    want = np.degrees(turns)
    assert np.allclose(e, want, atol=1.0), (legs, sign, e)
    assert (np.abs(e[list(legs)]) >= zerocheck.SAFE_DEG).all() and (
        np.abs(np.delete(e, legs)) < zerocheck.SAFE_DEG
    ).all()
    assert (
        rms <= 2 * NOISE_PX and np.abs(seen - pose)[:3].max() < 1.0
    )  # (the stickers' own pose, whatever the reads say)


def test_the_board_judges_when_it_is_in_view_and_the_stickers_when_it_is_not(rig_json, docs):
    cam, _, doc = docs
    model = GeomModel(doc, rig_json)
    board_ids, board_px = np.arange(MIN_IDS), np.zeros((MIN_IDS, 2))
    sids, spx = _seen(rig_json, doc, cam, home_pose() + UP)
    assert model.target(board_ids, board_px, sids, spx)[0] is model.vb
    assert (
        model.target(board_ids[:-1], board_px[:-1], sids, spx)[0] is not model.vb
    )  # (one corner short of a board still: the stickers')
    with pytest.raises(NotPlaceable, match="12 or more of one"):
        model.target(board_ids[:-1], board_px[:-1], sids[: MIN_IDS - 1], spx[: MIN_IDS - 1])


def test_with_no_stickers_fitted_the_refusal_says_so(rig_json, docs):
    cam, board_only, doc = docs
    sids, spx = _seen(rig_json, doc, cam, home_pose() + UP)
    with pytest.raises(NotPlaceable, match="no stickers fitted"):
        GeomModel(board_only, rig_json).judge(np.zeros(6), np.zeros(0, int), np.zeros((0, 2)), sids, spx)


def test_the_hubs_judge_takes_the_stickers_corners_of_a_still(rig_json, docs):
    """host/camera/visionwork.py judge: the still carries `sids`, `spx` (camd's); the row counts them."""
    cam, _, doc = docs
    pose, ik = home_pose() + UP, CrankIK(rig_json)
    sids, spx = _seen(rig_json, doc, cam, pose, seed=1)
    turns = np.radians(TURN_DEG) * np.array([1, 0, 1, 0, 1, 0])
    still = {
        "q": (ik.reach(pose)[0] - turns).tolist(),
        "ids": [],
        "px": [],
        "sids": sids.tolist(),
        "spx": spx.tolist(),
        "mono": 1.0,
    }
    row = VisionWork(rig_json).judge(None, still, doc)
    assert (
        row["bad"] == [0, 2, 4]
        and row["sticker_corners"] == len(sids)
        and row["corners"] == 0
        and row["target"] == "stickers"
    )


def test_a_still_is_made_of_the_stickers_corners_when_the_board_shows_too_few(rig_json, docs):
    """host/cal/stills.py stills(rows, "stickers"): the zero check's still (host/camera/visionacquire.py acquire) with the board off."""
    cam, _, doc = docs
    sids, spx = _seen(rig_json, doc, cam, home_pose() + UP)
    rows = [
        {"t": 0.1 * k, "q": [0.0] * 6, "ids": [], "px": [], "sids": sids.tolist(), "spx": spx.tolist()}
        for k in range(6)
    ]
    assert stills(rows) == []
    (s,) = stills(rows, "stickers")
    assert s.target == "stickers" and list(s.ids) == sids.tolist() and np.allclose(s.px, spx)
