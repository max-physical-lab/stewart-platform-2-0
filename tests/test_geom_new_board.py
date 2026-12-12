"""A new board on the plate (host/cal/geomstore.py board, seed_place; host/cal/geomfit.py record_target): the store's lens and camera are
kept, the new board's map starts at zero and its place is found from stills, whichever of the plate's three flats it was put on by (12-05:
the calibration plate replaced the paper board, put on turned ~120°, and the fit started from the paper board's place)."""

import json
from dataclasses import asdict

import numpy as np
import pytest

from host.cal import geomfit as GF
from host.cal import geomstore as GS
from host.sense.board import VisionBoard
from host.sense.lens import Lens
from hw.camera import Camera
from space.scene import home_pose
from vision.plate import PLATE_TARGET
from vision.target import PAPER_BOARD


def _store(rig_json, camera):
    cam = Camera(rig_json)
    vb = VisionBoard(rig_json, PAPER_BOARD, Lens(np.array([[cam.f, 0, cam.cx], [0, cam.f, cam.cy], [0, 0, 1.0]]), np.zeros(5)))
    p = {**vb.zeros(), "camera": np.asarray(camera, float), "place": np.array([1.0, -1.0, -120.0])}
    return json.loads(json.dumps({"rev": 1, **GS.sections(vb, p, np.zeros(66), {"accepted": True})}))


def test_a_new_board_keeps_the_camera_and_starts_its_map_and_place_at_zero(rig_json):
    camera = [1.0, -2.0, 0.5, 0.3, -0.2, 0.1]
    doc = _store(rig_json, camera)
    vb, p = GS.board(doc, rig_json, PLATE_TARGET)
    assert vb.target == PLATE_TARGET and len(p["map"]) == 3 * vb.n
    assert np.allclose(p["camera"], camera) and np.allclose(p["place"], 0) and np.allclose(p["map"], 0)
    vb0, p0 = GS.board(doc, rig_json, PAPER_BOARD)  # (the store's own board: its values as stored)
    assert vb0.target == PAPER_BOARD and np.allclose(p0["place"], [1.0, -1.0, -120.0])


@pytest.mark.parametrize("yaw", [118.0, -121.0, 2.0])
def test_the_place_is_found_whichever_flat_the_board_was_put_on_by(rig_json, yaw):
    doc = _store(rig_json, [0.5, 0.5, -1.0, 0.2, 0.1, -0.3])
    vb, p = GS.board(doc, rig_json, PLATE_TARGET)
    truth = {**p, "place": np.array([2.0, -3.0, yaw])}
    home = np.asarray(home_pose(), float)
    poses = [home + d for d in ([0, 0, 0, 0, 0, 0], [5, -5, 5, 3, -2, 4], [-5, 5, -5, -3, 2, -4])]
    ids = np.flatnonzero(PLATE_TARGET.usable())
    rng = np.random.default_rng(0)
    obs = []
    for pose in poses:
        raw = vb.predict(pose, truth, ids)
        ok = (raw[:, 0] > 20) & (raw[:, 0] < vb.cam0.w - 20) & (raw[:, 1] > 20) & (raw[:, 1] < vb.cam0.h - 20)
        obs.append((ids[ok], raw[ok] + rng.normal(0, 0.3, (int(ok.sum()), 2))))
    place, rms = GS.seed_place(vb, p, poses, obs)
    assert np.allclose(place, [2.0, -3.0, yaw], atol=[0.2, 0.2, 0.1]) and rms < 0.5


def test_the_records_target_is_their_headers_and_two_boards_are_refused():
    t = {k: (list(v) if isinstance(v, tuple) else v) for k, v in asdict(PLATE_TARGET).items()}
    assert GF.record_target([{"rev": 1}]) is None
    assert GF.record_target([{"target": t}, {"target": json.loads(json.dumps(t))}]) == PLATE_TARGET
    with pytest.raises(ValueError, match="different boards"):
        GF.record_target([{"target": t}, {"target": {k: (list(v) if isinstance(v, tuple) else v) for k, v in asdict(PAPER_BOARD).items()}}])


def test_a_marker_write_after_the_record_leaves_its_stills_in_the_stores_frame(tmp_path):
    """The rev alone moves (the slip guard's zeros marker: rev 1984 -> 1985 left every still "another frame", and a new board had none to be
    placed from); a re-zero between two records is another frame."""
    zero, turns = [0.1] * 6, [-1, 0, 0, 0, 0, 0]
    for name, rev, z in (("a", 7, zero), ("b", 9, [0.2] * 6)):
        d = tmp_path / name
        d.mkdir()
        header = {"header": {"rev": rev, "zero": z, "turns": turns}}
        (d / "stills.jsonl").write_text(json.dumps(header) + "\n" + json.dumps({"k": 0, "tag": "home"}) + "\n")
    _, rows, _ = GF.load([tmp_path / "a", tmp_path / "b"])
    assert GF.frames({"rev": 8, "zero": zero, "turns": turns}, rows) == {8: 0, None: 0, 7: 0, 9: 1}
