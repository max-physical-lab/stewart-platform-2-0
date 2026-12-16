"""host/cal/geomjudge.py GeomModel.judge places the plate from the camera, not from the reads (issue #428). Six legs each a whole crank turn off
(the 2026-11-29 incident) leave reads that often have no FK pose; the camera judge must still give the pose it sees and name every leg's turn,
or the zero check has no still exactly where it is needed. The frames are the emulator's marker camera: the sim camera's projection and noise
(host/sense/marker.py pixels, observe: what host/emu/markersensor.py exposes) through the wire row and the host's EmuMarkCam."""

import itertools
import json
import os
import time

import numpy as np
import pytest

from host.calrun import zerocheck
from host.camera.visionwork import VisionWork
from host.cal import geomstore as GS
from host.cal.geomjudge import GeomModel
from host.emu.emumarkcam import EmuMarkCam
from host.emu.markwire import pack_row
from host.sense import NotPlaceable
from host.sense.board import VisionBoard
from host.sense.lens import Lens
from host.sense.marker import USABLE, observe, pad, pixels
from hw.camera import Camera
from kin.crank import CrankIK
from space.scene import home_pose
from vision.plate import PLATE_TARGET

TURN_DEG = zerocheck.TURN_DEG
POSES = {"home": home_pose(), "off home": home_pose() + np.array([8.0, -6.0, 10.0, 3.0, -2.0, 5.0])}
NOISE_PX = (
    0.3  # the sim camera's pixel noise (plant/sensor.py CameraSpec) is of this order; the judge's residual says it back
)


def _emu_frame(cam, pose, seed=0):
    """One frame of the plate at `pose` as the host receives it from the emulator's marker camera: the sim camera's corners (noise included) as a wire row on a pipe."""
    ids, seen = observe(pixels(pose, cam), cam, NOISE_PX, np.random.default_rng(seed), USABLE)
    r, w = os.pipe()
    os.write(w, pack_row(1.0, 1.02, pad(ids, seen)))
    os.close(w)
    c = EmuMarkCam(r, None, lambda: 0.0, lambda: 10.0)
    out, end = [], time.monotonic() + 5
    while not out and time.monotonic() < end:
        out += c.update()
        time.sleep(0.005)
    assert out, "the emulated camera gave no frame"
    return out[0]


@pytest.fixture(scope="module")
def judge_doc(rig_json):
    cam = Camera(rig_json)
    vb = VisionBoard(
        rig_json, PLATE_TARGET, Lens(np.array([[cam.f, 0, cam.cx], [0, cam.f, cam.cy], [0, 0, 1.0]]), np.zeros(5))
    )
    return cam, json.loads(json.dumps(GS.sections(vb, vb.zeros(), np.zeros(66), {"accepted": True}, np.zeros(6))))


@pytest.mark.timing  # a latency claim: the judge answers in a fraction of a second (a speed)
@pytest.mark.parametrize("pose_name", list(POSES))
def test_six_legs_a_turn_off_are_named_by_the_camera_though_their_reads_have_no_fk_pose(rig_json, judge_doc, pose_name):
    cam, doc = judge_doc
    pose, ik, model = POSES[pose_name], CrankIK(rig_json), GeomModel(doc, rig_json)
    q, frame = ik.reach(pose)[0], _emu_frame(cam, pose)
    assert frame.ids is not None and len(frame.ids) > 100
    e_true, rms_true, pose_true = model.judge(q, frame.ids, frame.marks)
    assert (
        np.abs(e_true).max() < 0.5 and rms_true < 2 * NOISE_PX
    )  # (the truth reads: no turn, the camera's pose is the plate's)
    unplaced = 0
    for signs in itertools.product((-1, 1), repeat=6):  # every way six legs can each be a turn off
        turns = np.array(signs) * np.radians(TURN_DEG)
        reads = q - turns
        try:
            ik.forward(reads, guess=model.home)
        except ValueError:
            unplaced += 1  # (the reads have no pose: the case the camera must still judge)
        e, rms, pose_seen = model.judge(reads, frame.ids, frame.marks)
        assert np.allclose(e, np.array(signs) * TURN_DEG, atol=0.5), (signs, e)  # every leg's whole turn, with its sign
        assert rms == pytest.approx(rms_true, abs=1e-3) and np.allclose(
            pose_seen, pose_true, atol=1e-3
        )  # the camera's own pose, whatever the reads say
        assert (np.abs(e) >= zerocheck.SAFE_DEG).all()  # (the zero check's safety bound refuses all six)
    assert unplaced >= 8, f"{unplaced} of 64 sign patterns have no FK pose: the test must exercise the camera-only case"


def test_the_visionwork_child_judges_reads_without_an_fk_pose(rig_json, judge_doc):
    """The judge the hub runs (host/camera/visionwork.py judge, given the session's identification): a still of reads with no FK pose is a row, not an error."""
    cam, doc = judge_doc
    pose, ik = POSES["home"], CrankIK(rig_json)
    q, frame = ik.reach(pose)[0], _emu_frame(cam, pose, seed=1)
    turns = np.radians(TURN_DEG) * np.array(
        [-1, -1, -1, 1, 1, -1]
    )  # FK has no pose for these reads (the issue's evidence class)
    with pytest.raises(ValueError, match="FK did not converge"):
        ik.forward(q + turns, guess=home_pose())
    still = {"q": (q + turns).tolist(), "ids": frame.ids.tolist(), "px": frame.marks.tolist(), "mono": 1.0}
    row = VisionWork(rig_json).judge(None, still, doc)
    assert row["bad"] == list(range(6)) and np.allclose(row["e_deg"], -np.degrees(turns), atol=0.5)
    assert row["plate"] is not None and np.abs(np.asarray(row["plate"]) - pose)[:3].max() < 1.5


def test_a_leg_with_no_read_still_gets_the_cameras_pose_and_the_other_legs_their_turns(rig_json, judge_doc):
    """q holds NaN for a leg that gave no read: the camera alone places the plate (the finite check in `_starts`), so the pose is the truth's, the legs with reads keep their error, the silent one's is NaN."""
    cam, doc = judge_doc
    pose, ik, model = POSES["off home"], CrankIK(rig_json), GeomModel(doc, rig_json)
    q, frame = ik.reach(pose)[0], _emu_frame(cam, pose, seed=2)
    reads = q.copy()
    reads[2] = np.nan
    e, rms, seen = model.judge(reads, frame.ids, frame.marks)
    assert np.isnan(e[2]) and np.isfinite(np.delete(e, 2)).all()
    assert np.allclose(np.delete(e, 2), 0.0, atol=0.5) and rms <= 2 * NOISE_PX
    assert np.abs(seen - pose)[:3].max() < 1.5


def test_a_pose_no_leg_reaches_is_not_judged_whatever_its_rms(rig_json, judge_doc):
    """#672: the corners fit a plate that no leg can hold (a board on another flat of the plate reads so): its rms is as good as a true pose's,
    some legs have no crank angle (NaN), and it must not be handed on as the plate's pose; the retired skip judge's camera_pose refused it the same way."""
    cam, doc = judge_doc
    ik, model = CrankIK(rig_json), GeomModel(doc, rig_json)
    far = home_pose() + np.array(
        [0.0, 0.0, 0.0, 0.0, 0.0, 170.0]
    )  # (the plate turned about its axis: all its corners in view)
    assert not ik.reach(far)[1].all()  # (precondition: a pose the legs cannot close, that the camera still sees)
    frame = _emu_frame(cam, far)
    assert frame.ids is not None and len(frame.ids) > 100
    with pytest.raises(NotPlaceable, match="no leg reaches the pose"):
        model.judge(ik.reach(home_pose())[0], frame.ids, frame.marks)
