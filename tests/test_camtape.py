"""#423 (a)-(c): a tape's `frame` events carry the camera's observation, REAL's from camd and SIM's from the virtual camera, in the same fields.

REAL: the hub's one reader of camd (host/camera/visionstream.py) is tapped by the recording; the frames land in the tape with the board's pixels at their
ids, the plate pose the judge gave, and `simulated` false. SIM: the pixels are the board's corners at the twin's pose through the vision calibration,
checked here by reprojecting with the same calibration (pixel tolerance PX_TOL) and by recovering the pose from the pixels (POSE_TOL). The schema is add-only."""

import dataclasses
import gzip
import json
import sys
from collections.abc import Iterable
from concurrent.futures import Future
from types import SimpleNamespace
from typing import Any, cast

import numpy as np

from core.rig import rig_of
from host.served import recwrite
from host.base.worker import Worker
from host.camera.visionstream import VisionStream
from hwc.motor.readhist import ReadFeed
from host.sense import marker as MR
from host.served import realrecord, simcam
from host.tapes import lineio, tape
from host.tapes.runlog import Health, RunLog
from hwc.motor.linkvocab import Status, StatusMsg
from tests.livestub import runner_stub
from host.tapes.tapeout import write_run
from hw.camera import Frame
from vision.sensor import NO_TRUTH

PX_TOL = 0.05  # px: a frame's pixels against the twin's pose reprojected independently (the pose is the reads' linear interpolation through the FK: ~5 µm, 0.03 px)
POSE_TOL = 0.02  # mm and deg: the pose recovered from the tape's pixels (Gauss-Newton on the camera model) against the pose the tape holds (1e-4 px rounding)
LEGS = 6


class _Meter:
    def reset(self, *a):
        pass

    def local(self, *a):
        return float("nan")

    def heard(self, *a, **k):
        pass


def _truth(t: np.ndarray) -> np.ndarray:
    """The plate's pose (mm, deg) at host times t: a 1 Hz sway, a heave and a tilt (all legs reachable)."""
    s = np.sin(2 * np.pi * t)
    return np.stack([6 * s, 4 * np.cos(2 * np.pi * t), 2 * s, 1.5 * s, -1.0 * np.cos(2 * np.pi * t), 2.0 * s], axis=1)


def _sim_run(secs: float = 2.0) -> tuple[RunLog, np.ndarray]:
    """A simulated machine's RunLog: the cranks the CAD IK gives for _truth at 200 Hz, a 120 fps camera with no ball (its `px` empty), its exposures in `frame_truth_t`."""
    from host.session.host import Host

    rig = rig_of()
    ik = Host(rig).ik
    t = 50.0 + np.arange(int(secs * 200)) / 200
    q, last = [], ik.solve(np.zeros(6), np.zeros(6))
    for p in _truth(t - 50.0):
        last, ok = ik.reach(p, last)
        assert ok.all()
        q.append(last.copy())
    q = np.array(q)
    exp = 50.0 + 0.1 + np.arange(int((secs - 0.2) * 120)) / 120
    run = RunLog(
        t,
        q,
        np.zeros((len(t), 6)),
        np.tile(t[:, None], (1, 6)),  # (a distinct stamp per tick: every tick is a read)
        np.zeros(len(t)),
        q,
        exp + 0.02,
        [None] * len(exp),
        health=Health.absent(),
        frame_truth_t=exp,
    )
    return run, exp


def _read(path) -> tuple[list[dict], RunLog]:
    lines = list(lineio.lines(path))
    return [x for x in lines if x.get("type") == "frame"], RunLog.from_tape(path)


def test_a_sim_tape_holds_the_board_at_the_twins_pose_and_it_reprojects(monkeypatch, tmp_path):
    from hw.camera import Camera

    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(tape, "calibration_identity", lambda: {"calibration_sha": "cafe"})
    run, exp = _sim_run()
    meta = {"kind": "script", "machine": "emu", "rate": 200.0, "ended": "done", "loop": None}
    recwrite.make(run, None, "sim1", "sim", meta, str(tmp_path / "runs"))
    frames, back = _read(tmp_path / "tapes" / "sim1.tape.mcap")
    hdr = tape.read(str(tmp_path / "tapes" / "sim1.tape.mcap")).header
    assert hdr["meta"]["camera"]["source"] == "simulated" and hdr["meta"]["camera"]["model"] == "cad"
    assert len(frames) == len(exp) and all(f["simulated"] is True for f in frames) and back.frame_simulated
    cam = Camera(rig_of())
    local = MR.local_of(cam)
    worst_px = worst_pose = 0.0
    seen_counts = []
    for f, t_exp, pose_tape in zip(frames, exp, back.frame_pose, strict=True):
        truth = _truth(np.array([t_exp - 50.0]))[0]  # (the twin's pose, from the trajectory itself, not from the tape)
        worst_pose = max(worst_pose, float(np.abs(np.asarray(f["pose"]) - truth).max()))
        px = np.array([[np.nan if c is None else c for c in r] for r in f["px"]], float)
        assert px.shape == (MR.N_IDS, 2)
        ids = np.flatnonzero(np.isfinite(px).all(1))
        seen_counts.append(len(ids))
        want = MR.pixels(truth, cam, local[ids])
        worst_px = max(worst_px, float(np.abs(px[ids] - want).max()))
        assert set(ids) <= set(np.flatnonzero(MR.USABLE))  # (only the printed corners)
        if f is frames[len(frames) // 2]:  # the pose the pixels give back (the one estimator of host/sense/marker.py)
            got, _ = MR.pose_from_pixels(px, cam, local, truth + 0.5)
            assert np.abs(got - pose_tape).max() < POSE_TOL
    assert worst_px < PX_TOL, worst_px
    assert worst_pose < 5e-3, worst_pose  # mm, deg: the interpolation of the reads through the FK
    assert min(seen_counts) > 100  # (the board is in view all through the sway: most of its 137 printed corners)


def test_a_frame_with_a_ball_keeps_its_ball_pixel_and_gets_the_pose(monkeypatch, tmp_path):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    run, exp = _sim_run(1.0)
    run = dataclasses.replace(run, frame_px=[*run.frame_px[:3], np.array([[100.0, 200.0]]), *run.frame_px[4:]])
    out, meta = simcam.virtual_frames(run)
    px3, px4 = out.frame_px[3], out.frame_px[4]
    assert (
        px3 is not None
        and px3.shape == (1, 2)
        and out.frame_pose[3] is not None
        and px4 is not None
        and px4.shape == (MR.N_IDS, 2)
    )
    assert meta["frames"] == len(exp) and out.frame_simulated


def test_the_tape_is_add_only_an_old_frame_event_still_reads(tmp_path):
    run, _ = _sim_run(0.6)
    p = write_run(
        tmp_path / "t.tape.mcap",
        tape.header(
            "script",
            channels=recwrite.SCRIPT_CHANNELS,
            machine="emu",
            scale=None,
            hz=200.0,
            fw=None,
            cfg=None,
            calibration_sha="x",
            name="t",
            label="t",
            meta={},
        ),
        run,
        trim=None,
        loop=None,
        ended="done",
    )
    lines = list(lineio.lines(p))
    news = [x for x in lines if x.get("type") == "frame"]
    assert {"kind", "type", "t_ready", "t_exp", "px"} <= set(news[0]) and set(news[0]) - {
        "kind",
        "type",
        "t_ready",
        "t_exp",
        "px",
    } == {"pose", "simulated"}
    assert (
        news[0]["pose"] is None and news[0]["simulated"] is False
    )  # (a run nobody made virtual: no pose, not simulated)
    old = tmp_path / "old.tape.jsonl.gz"  # a tape from before #423: the same lines without the two new keys
    with gzip.open(old, "wt") as f:
        for x in lines:
            if x.get("type") == "frame":
                x = {k: v for k, v in x.items() if k not in ("pose", "simulated")}
            f.write(json.dumps(x) + "\n")
    back = RunLog.from_tape(old)
    assert len(back.frame_t) == len(news) and back.frame_pose == [] and back.frame_simulated is False


# ---- REAL: camd's detections through the hub's one reader ----


class _Judge:
    """The judge child: every still is placed at POSE with a fit of 0.2 px (`plate`), or at 3 px (a poor fit)."""

    def __init__(self, pose, rms_px=0.2):
        self.pose, self.rms_px = pose, rms_px

    def call(self, name, still, geom=None):
        f: Future = Future()
        f.set_result(
            {
                "e_deg": [0.0] * 6,
                "rms_px": self.rms_px,
                "corners": len(still["ids"]),
                "bad": [],
                "q_rad": [0.0] * 6,
                "mono": 0.0,
                "plate": list(self.pose),
            }
        )
        return f

    def close(self):
        pass


def _stream(judge):
    reads = ReadFeed(lambda: None, lambda: np.zeros(LEGS), LEGS)
    s = VisionStream(
        reads=reads,
        store_path="calibration.json",
        on_row=lambda r: None,
        tau_s=0.03,
        tau_sd_s=2e-4,
        fetch=lambda since, wait: {"head": 0, "dets": []},
        worker=cast(Worker, judge),
    )
    for k in range(0, 300):  # the encoders: every drive read along q = 0.01 t (rad)
        t = k / 67.0
        s.hist.feed(SimpleNamespace(t=np.full(LEGS, t), q=np.full(LEGS, 0.01 * t)))
    return s


def _det(seq: int, mono: float, ids: Iterable[int] = range(0, 60)):
    ids = list(ids)
    return {"seq": seq, "mono": mono, "wall": 1.7e9 + mono, "ids": ids, "px": [[100.0 + i, 200.0 + 2 * i] for i in ids]}


class _Clock:
    """The link's clock: link s = monotonic s + 1000 (the tape's times are link s, camd's frames are on the host's monotonic clock)."""

    def at_monotonic(self, mono):
        return mono + 1000.0


def _runner():
    return runner_stub(rate=200.0, clock=_Clock(), since=lambda mark, to=None: {"ticks": 3})


def _recording(monkeypatch, tmp_path, machine="real:/dev/x"):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    monkeypatch.setattr(tape, "calibration_identity", lambda: {"calibration_sha": "cafe"})
    host = SimpleNamespace(
        tick=lambda t, st: np.zeros(6),
        frame=lambda f: None,
        setpoint=np.zeros(6),
        sync=SimpleNamespace(theta=0.0),
        t=1000.0,
        trim=None,
        legs_geom=None,
    )  # (legs_geom None: CAD's legs, no mechanism section to record, host/served/realrecord.py _legs_meta)
    mach = SimpleNamespace(msg=None, link=None, has_firmware=False, health=lambda: [])
    return host, mach, realrecord.ServedRecording("cam1", "cam test", {"kind": "script", "machine": machine})


def test_a_recording_started_in_fault_keeps_the_fault_reason(monkeypatch, tmp_path):
    """#1237: a fault entered before the recording started (an emulated move home faulting first)
    was lost -- the tap sees no fault event and the meta carried none. The fault standing at
    attach is snapshotted into the meta and lands in the tape header."""
    host, mach, rec = _recording(monkeypatch, tmp_path)
    fault = "injected fault: leg 2 silent"
    mach.msg = StatusMsg(
        0, Status(np.zeros(6), np.zeros(6), state="fault", fault=fault), fw=1, cfg=2, tgt=0, ack=0, qok=0x3F
    )
    rec.attach(host, cast(Any, mach), _runner())
    assert rec.meta.get("fault") == fault
    for k in range(3):
        host.tick(1000.0 + k * 0.005, SimpleNamespace(t=np.zeros(6), q=np.zeros(6)))
    rec.detach()
    recwrite.make(rec.run(), None, "cam1", "cam test", rec.meta, str(tmp_path / "runs"))
    header = list(lineio.lines(tmp_path / "tapes" / "cam1.tape.mcap"))[0]
    assert header["meta"].get("fault") == fault


def test_a_real_recording_keeps_camds_detections_as_frames_in_the_tape(monkeypatch, tmp_path):
    pose = (1.0, 2.0, 3.0, 0.1, 0.2, 0.3)
    s = _stream(_Judge(pose))
    host, mach, rec = _recording(monkeypatch, tmp_path)
    rec.attach(host, cast(Any, mach), _runner(), camera=s)
    assert s.tap is not None and rec.meta["camera"] == {"source": "camd", "tau_s": 0.03, "tau_sd_s": 2e-4}
    for k in range(3):
        host.tick(1000.0 + k * 0.005, SimpleNamespace(t=np.zeros(6), q=np.zeros(6)))
    s.submit(_det(1, 2.0))
    s.submit(_det(2, 2.1, ids=[3, 4]))  # (two corners: not judged, still a frame)
    s.collect()
    rec.detach()
    assert s.tap is None
    s.submit(_det(3, 2.2))
    s.collect()  # (after the detach: not kept)
    assert rec.cam_frames == 2
    recwrite.make(rec.run(), None, "cam1", "cam test", rec.meta, str(tmp_path / "runs"))
    frames, back = _read(tmp_path / "tapes" / "cam1.tape.mcap")
    assert len(frames) == 2 and [f["simulated"] for f in frames] == [False, False]
    f0, f1 = frames
    assert (
        abs(f0["t_ready"] - 1002.0) < 1e-9 and abs(f0["t_exp"] - 1001.97) < 1e-9
    )  # (link s; the exposure is the arrival less τ)
    assert f0["pose"] == list(pose)
    px = np.array([[np.nan if c is None else c for c in r] for r in f0["px"]], float)
    assert (
        px.shape == (MR.N_IDS, 2)
        and np.isfinite(px[:60]).all()
        and np.isnan(px[60:]).all()
        and px[5].tolist() == [105.0, 210.0]
    )
    assert (
        f1["pose"] is None
        and np.isfinite(np.array([[np.nan if c is None else c for c in r] for r in f1["px"]], float)).any()
    )
    assert back.frame_simulated is False and back.frame_pose[0] is not None and back.frame_pose[1] is None
    assert (
        tape.read(str(tmp_path / "tapes" / "cam1.tape.mcap")).header["meta"]["camera"]["source"] == "camd"
    )  # (no virtual camera made on a real tape)


def test_a_ball_head_run_does_not_keep_the_board_streams_empty_detections(monkeypatch, tmp_path):
    """#608: with the ball head on, camd's board stream still sends empty detections (~15 a second); they are not the ball's misses, so the tape holds
    none of them (counted in meta), while a detection with corners is still a frame."""
    s = _stream(_Judge((0.0,) * 6))
    host, mach, rec = _recording(monkeypatch, tmp_path)
    rec.attach(host, cast(Any, mach), _runner(), camera=s)
    host.tick(1000.0, SimpleNamespace(t=np.zeros(6), q=np.zeros(6)))
    s.submit(_det(1, 2.0, ids=[]))
    s.collect()
    assert rec.cam_frames == 1  # (no ball head yet: an empty board detection is a frame, as ever)
    host.frame(
        Frame(1002.48, 1002.5, np.array([320.0, 240.0]), NO_TRUTH)
    )  # a ball head's frame, through the host's own path
    s.submit(_det(2, 2.6, ids=[]))
    s.submit(_det(3, 2.7, ids=[3, 4]))
    s.collect()
    rec.detach()
    assert rec.cam_frames == 2 and rec.meta["camera_empty_skipped"] == 1
    assert [px is None for px in rec.run().frame_px] == [
        True,
        False,
        False,
    ]  # the early empty, the ball's frame, the board's corners


def test_a_poor_fit_is_a_frame_without_a_pose(monkeypatch, tmp_path):
    s = _stream(_Judge((0.0,) * 6, rms_px=3.0))
    host, mach, rec = _recording(monkeypatch, tmp_path)
    rec.attach(host, cast(Any, mach), _runner(), camera=s)
    host.tick(1000.0, SimpleNamespace(t=np.zeros(6), q=np.zeros(6)))
    s.submit(_det(1, 2.0))
    s.collect()
    rec.detach()
    assert rec.cam_frames == 1 and rec.run().frame_pose == []


def test_a_simulated_machine_takes_no_detections_and_a_second_recording_is_refused(monkeypatch, tmp_path):
    s = _stream(_Judge((0.0,) * 6))
    host, mach, rec = _recording(monkeypatch, tmp_path, machine="emu")
    rec.attach(host, cast(Any, mach), _runner(), camera=s)
    assert (
        s.tap is None and "camera" not in rec.meta
    )  # (SIM's camd, if any, is not its camera: its frames are made when the tape is)
    rec.detach()
    host, mach, first = _recording(monkeypatch, tmp_path)
    first.attach(host, cast(Any, mach), _runner(), camera=s)
    second = realrecord.ServedRecording("cam2", "x", {"kind": "script", "machine": "real:/dev/x"})
    try:
        second.attach(SimpleNamespace(**{**host.__dict__}), cast(Any, mach), _runner(), camera=s)
        raise AssertionError("a second recording took the camera's detections")
    except RuntimeError as e:
        assert "another recording" in str(e)
    assert s.tap == first.cam_tap  # (the first's tap is untouched, and the refused attach left no wrapper behind)
    first.detach()
    assert s.tap is None


def test_past_cam_max_the_frames_are_counted_not_kept(monkeypatch, tmp_path):
    monkeypatch.setattr(realrecord, "CAM_MAX", 2)
    s = _stream(_Judge((0.0,) * 6))
    host, mach, rec = _recording(monkeypatch, tmp_path)
    rec.attach(host, cast(Any, mach), _runner(), camera=s)
    for k in range(5):
        s.submit(_det(k, 2.0 + k * 0.1))
    s.collect()
    assert rec.cam_frames == 2 and rec.meta["camera_dropped"] == 3
    rec.detach()


def test_a_kept_frame_costs_what_cam_bytes_says():
    """CAM_BYTES (what CAM_MAX of them take, on top of TAP_BUDGET) is the measured size of one kept frame: its padded pixel array, pose and tuple."""
    px = MR.pad(np.arange(137), np.zeros((137, 2)), MR.N_IDS)
    pose = np.zeros(6)
    t = (1234.5, px, 1234.4, pose)
    size = (
        sys.getsizeof(t) + sys.getsizeof(px) + sys.getsizeof(pose) + 2 * 24 + 8
    )  # (an array owning its data reports it)
    assert size <= realrecord.CAM_BYTES <= 1.3 * size, size
