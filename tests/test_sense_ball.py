"""`sense`'s ball over the camera path balance uses: camd's real ball head on a rendered picture (a ball of known place and size on a tilted
plate), the hub's lazy subscription, the frame taken in by a tick-like poll and projected on the plate."""

from collections.abc import Iterator
from contextlib import contextmanager
from itertools import pairwise
import os
import tempfile
import threading
import time
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from core.rig import rig_of
from host.calrun import camdctl
from host.camera import camproxy
from host.contract.verbtable import VERBS as verbs
from host.served import realball, realcmd, realsensor
from host.served.realsensor import RealSensor
from hw.camera import Camera, Frame
from kin.crank import pose_rotation
from tests.livestub import host_stub, live_stub, runner_stub, session_stub
from tests.test_camd import FakeSrc
from tests.test_camera_hold import Camd as FakeCamd
from tests.waiting import holds_within
from vision import camd, camd_uds, cli, synth
from vision.detect import DetectorSpec
from vision.remote import RemoteSensor
from vision.source import Grab
from vision.target import Target

POSE = np.array([2.0, -3.0, 1.0, 4.0, -3.0, 0.0])  # the plate: x y z mm from home, roll pitch yaw deg
CENTER = np.asarray(rig_of()["platform"]["center"], float)


class Still(FakeSrc):
    """A camera looking at one picture, a frame every 10 ms until closed."""

    def __init__(self, picture: np.ndarray):
        super().__init__()
        self.picture, self.i = picture, 0

    def read(self, want=None):
        if self.stop.is_set():
            return None
        time.sleep(0.01)
        self.i += 1
        return Grab(self.picture, time.monotonic(), None, self.i)


class SlowSwitch(Still):
    """The board profile's darkness until the switch (0.35 s), then the lit picture: camd reopening on the ball profile."""

    def __init__(self, lit: np.ndarray, dark: np.ndarray):
        self.dark, self.t0 = dark, time.monotonic()  # (before super: its grab thread may read at once)
        super().__init__(lit)

    def read(self, want=None):
        if self.stop.is_set():
            return None
        time.sleep(0.01)
        self.i += 1
        picture = self.dark if time.monotonic() - self.t0 < 0.35 else self.picture
        return Grab(picture, time.monotonic(), None, self.i)


def _picture(cam: Camera, xy, radius: float) -> np.ndarray:
    R, x = pose_rotation(*POSE[3:]), CENTER + POSE[:3]
    ball = x + R @ np.array([*xy, cam.plate_top + radius])
    return synth.render(cam, R, x, ball, radius, synth.Imaging(), np.random.default_rng(1))


def _session(sensor: RealSensor, age: float = 0.0) -> SimpleNamespace:
    """What `ball` reads of a session: its sensor, its clock, the plate as the host believes it (drives on), from a tick `age` s away."""
    host = SimpleNamespace(power="on", belief=lambda _t: (pose_rotation(*POSE[3:]), CENTER + POSE[:3], age))
    return session_stub(runner=runner_stub(sensor=sensor), clock=SimpleNamespace(now=time.monotonic), host=host)


@pytest.fixture(autouse=True)
def _own_camd_answers_whether_recording(monkeypatch):
    """`ball` asks the machine's real camd (its own port) whether it is recording; these tests run their own camd, so the question is
    answered here, once for the file (#1997). A test that needs another answer replaces it, as the recording tests do."""
    monkeypatch.setattr(camproxy, "health", lambda: {})


@contextmanager
def _ticked(remote: RemoteSensor, cam: Camera) -> Iterator[RealSensor]:
    """The sensor the session builds on `remote`, polled as the tick polls it."""
    sensor, done = RealSensor(remote, cam, time.monotonic), threading.Event()
    runner = runner_stub(host=host_stub(setpoint=None), sensor=sensor)

    def tick() -> None:
        while not done.is_set():
            realsensor.poll_sensor(runner, sensor)
            time.sleep(0.00125)

    ticking = threading.Thread(target=tick, daemon=True)
    ticking.start()
    try:
        yield sensor
    finally:
        done.set()
        ticking.join(5.0)
        sensor.close()


@contextmanager
def _camd(
    picture: np.ndarray, cam: Camera, tmp_path, monkeypatch, make_src=None
) -> Iterator[tuple[RealSensor, RemoteSensor, camd.Camd]]:
    """camd's real ball head on `picture` (or on `make_src()` per (re)open), and the session's sensor on it."""
    monkeypatch.setattr(camd, "OUT", tmp_path / "board")
    d = camd.Camd(lambda _p: make_src() if make_src is not None else Still(picture), Target())
    path = os.path.join(tempfile.mkdtemp(), "camd.sock")  # short: AF_UNIX paths are capped near 104 bytes
    threading.Thread(target=camd_uds.UdsServer(d, path).serve, daemon=True).start()
    assert holds_within(lambda: os.path.exists(path))
    remote = cli.sensor(f"camd:{path}", cam, lazy=True, **cli.ball_gate(cam, 20.0))
    assert isinstance(remote, RemoteSensor)
    try:
        with _ticked(remote, cam) as sensor:
            yield sensor, remote, d
    finally:
        d.src.close()


def test_sense_says_how_far_the_nearest_command_is_where_the_plates_pose_is_worked_out_from_it(tmp_path, monkeypatch):
    cam = Camera(rig_of())
    with _camd(_picture(cam, (30.0, -20.0), 20.0), cam, tmp_path, monkeypatch) as (sensor, _, _):
        known, worked_out = realball.ball(_session(sensor)), realball.ball(_session(sensor, age=0.0312))
    assert "pose_age_ms" not in known and worked_out["pose_age_ms"] == 31.2 and worked_out["on_plate"], worked_out


def test_sense_says_why_there_is_no_position_where_the_plates_pose_is_not_known(tmp_path, monkeypatch):
    cam = Camera(rig_of())
    with _camd(_picture(cam, (30.0, -20.0), 20.0), cam, tmp_path, monkeypatch) as (sensor, _, _):
        session = _session(sensor)
        session.host.belief = lambda _t: None
        got = realball.ball(session)
    assert got["seen"] and "pose is not known" in got["why"] and "xy_mm" not in got, got


@pytest.mark.parametrize("xy, radius", [((30.0, -20.0), 20.0), ((-25.0, 35.0), 27.0)])
def test_sense_reads_the_ball_through_camd(tmp_path, monkeypatch, xy, radius):
    cam = Camera(rig_of())
    with _camd(_picture(cam, xy, radius), cam, tmp_path, monkeypatch) as (sensor, _, _):
        got = realball.ball(_session(sensor))
    assert got.get("seen") and "why" not in got, got
    assert np.hypot(got["xy_mm"][0] - xy[0], got["xy_mm"][1] - xy[1]) < 1.5, got
    assert abs(got["radius_mm"] - radius) < 1.5 and got["on_plate"], got
    assert got["conf"] >= 0.5 and 0 <= got["age_ms"] < 1000 and got["t"] > 0, got


def test_no_ball_is_said_after_a_few_frames_not_the_whole_wait(tmp_path, monkeypatch):
    cam = Camera(rig_of())
    monkeypatch.setattr(
        realball, "SEEN_S", 5.0
    )  # (how long a frame may take to come: not how long a ball is looked for)
    with _camd(np.zeros_like(_picture(cam, (30.0, -20.0), 20.0)), cam, tmp_path, monkeypatch) as (sensor, _, _):
        realball.ball(_session(sensor))  # (the open)
        asked = time.monotonic()
        got = realball.ball(_session(sensor))
    assert got["seen"] is False and got["t"] - asked < 2.0, (got, got["t"] - asked)


def test_the_first_read_after_the_open_waits_out_the_profile_switch(tmp_path, monkeypatch):
    # #1059: the first read after camd (re)opens used to answer seen:false from the board-profile
    # frames inside LOOK_S, the ball appearing only once the ball profile is grabbing.
    cam = Camera(rig_of())
    lit = _picture(cam, (30.0, -20.0), 20.0)
    dark = np.zeros_like(lit)
    with _camd(lit, cam, tmp_path, monkeypatch, make_src=lambda: SlowSwitch(lit, dark)) as (sensor, _, _):
        got = realball.ball(_session(sensor))  # (the first read: cold)
    assert got.get("seen") and np.hypot(got["xy_mm"][0] - 30.0, got["xy_mm"][1] + 20.0) < 1.5, got


def test_reads_within_the_linger_open_camd_once_and_it_closes_after(tmp_path, monkeypatch):
    cam = Camera(rig_of())
    with _camd(_picture(cam, (30.0, -20.0), 20.0), cam, tmp_path, monkeypatch) as (sensor, remote, _):
        reads = [realball.ball(_session(sensor)) for _ in range(5)]
        assert all(r.get("seen") for r in reads), reads
        assert all(b["t"] > a["t"] for a, b in pairwise(reads)), reads  # (each a frame exposed after its own ask)
        assert remote.phase == "live" and remote.n["opened"] == 1 and remote.wants == 1
        monkeypatch.setattr(realsensor, "LINGER_S", 0.2)
        realball.ball(_session(sensor))
        assert holds_within(lambda: remote.phase == "idle")


def test_a_record_takes_the_camera_at_once_and_readers_are_told_until_it_ends(tmp_path, monkeypatch):
    cam = Camera(rig_of())
    with _camd(_picture(cam, (30.0, -20.0), 20.0), cam, tmp_path, monkeypatch) as (sensor, remote, d):
        monkeypatch.setattr(camproxy, "health", d.health)  # (what the hub asks camd's HTTP side)
        session = _session(sensor)
        assert realball.ball(session).get("seen") and d.health()["profile"] == "ball"
        live = live_stub(session=session, policy=verbs.policy_for("real"))
        ran: list[str] = []
        monkeypatch.setattr(realcmd.leasing, "check_run", lambda *a: None)
        monkeypatch.setitem(realcmd.REAL_HANDLERS, "calrun.lens.record", lambda *_: ran.append(d.health()["profile"]))
        monkeypatch.setattr(realcmd.realreads, "ran", lambda *a: None)
        t0 = time.monotonic()
        realcmd.run(live, 1, {"type": "calrun", "action": "lens.record", "name": "a"})
        assert (
            ran == ["board"] and remote.phase == "idle" and time.monotonic() - t0 < realball.SWITCH_S
        )  # (the linger is gone)
        d.record("cal", "plate", 20.0)
        assert "camera in use by the recording 'cal'" in realball.ball(session)["why"] and remote.phase == "idle"
        d.stop()
        assert realball.ball(session).get("seen")


def test_camd_lost_while_only_readers_look_leaves_the_camera_usable():
    fake = FakeCamd()
    remote = RemoteSensor(fake.path, DetectorSpec(), 650.0, 1280, 960, lazy=True)
    with _ticked(remote, Camera(rig_of())) as sensor:
        assert realball.ball(_session(sensor)).get("seen")
        fake.drop()
        assert holds_within(lambda: remote.phase == "idle")
        assert sensor.fault is None
        assert realball.ball(_session(sensor)).get("seen") and remote.n["opened"] == 2
        run = sensor.hold()  # (a run's hold: the same loss is now the camera's fault, for as long as the run holds it)
        fake.drop()
        assert holds_within(lambda: sensor.fault is not None)
        assert realball.ball(_session(sensor)) == {"why": sensor.fault} and remote.n["opened"] == 2
        assert holds_within(
            lambda: remote.report()["wants"] == 1
        )  # (the tick has let go of the look before it: only the run holds it now)
        run.release()
        assert realball.ball(_session(sensor)).get("seen") and remote.n["opened"] == 3 and sensor.fault is None


def test_a_look_whose_camera_stops_before_its_frame_says_why(monkeypatch):
    """Not that no frame came: the camera it had found live is gone, and the tick has let go of it."""
    fake = FakeCamd()
    remote = RemoteSensor(fake.path, DetectorSpec(), 650.0, 1280, 960, lazy=True)
    with _ticked(remote, Camera(rig_of())) as sensor:
        kept = sensor.linger
        with monkeypatch.context() as m:
            m.setattr(sensor, "linger", lambda hold: (fake.drop(), kept(hold)))
            assert realball.ball(_session(sensor)) == {"why": "camd closed the socket"}
        assert remote.phase == "idle" and realball.ball(_session(sensor)).get("seen")


def test_camd_control_goes_through_the_hub_and_refuses_under_a_recording_or_reader(monkeypatch):
    """#1212: `camd record|stop|profile` is the hub's (host/served/realcmd.py camd_verb, over
    camdctl.camd_control): a record is refused while a hub recording holds the camera, and what camd
    itself refuses (it records, or a reader has the ball stream) is said in camd's words."""

    live = live_stub(recs=SimpleNamespace(recording=SimpleNamespace(name="r1"), session_rec=None))
    with pytest.raises(ValueError, match="recording r1 holds the camera"):
        realcmd.camd_verb(live, None, {"action": "record", "name": "x", "mode": "plate"})
    live.recs.recording = None
    monkeypatch.setattr(
        camdctl,
        "camd_control",
        lambda action, **kw: {"ok": True, "echo": (action, kw)},
    )
    assert realcmd.camd_verb(live, None, {"action": "record", "name": "x", "mode": "plate"}) == {
        "ok": True,
        "echo": ("record", {"name": "x", "mode": "plate", "seconds": None}),
    }
    monkeypatch.setattr(camdctl, "camd_control", lambda action, **kw: {"ok": False, "msg": "HTTP 409: a reader has it"})
    with pytest.raises(ValueError, match="camd profile: HTTP 409: a reader has it"):
        realcmd.camd_verb(live, None, {"action": "profile", "name": "board"})


def _snap_of(picture, monkeypatch):
    """camd's /snap as the picture the fake camera is looking at (the plate re-read's input)."""
    _, body = cv2.imencode(".jpg", picture)
    monkeypatch.setattr(camproxy, "fetch", lambda path, timeout=3.0: (200, body.tobytes(), "image/jpeg"))


def _sensor_with_off_plate_newest(cam, picture, spots=()) -> RealSensor:
    """A RealSensor whose newest frame reports a confident candidate at the picture's left edge
    (off the plate: the stream's winner, #1170), over a local detector that searches `picture`."""
    from vision.detect import Detector
    from vision.sensor import VisionSensor

    det = Detector(DetectorSpec(**cli.ball_gate(cam, 20.0)), cam.f, (cam.cx, cam.cy))
    inner = VisionSensor(Still(picture), cam, det, autostart=False)
    sensor = RealSensor(inner, cam, time.monotonic)
    now = time.monotonic()
    sensor.newest = Frame(
        t=now + 5.0, ready=now, px=np.array([10.0, 480.0]), truth=np.full(2, np.nan), d_px=150.0, conf=0.99
    )
    sensor.frames, sensor.last = 1, now
    sensor.spots = tuple(spots)  # (spots the hub already learned are the room's: look)
    return sensor


def test_sense_prefers_the_ball_on_the_plate_over_an_off_plate_candidate(monkeypatch):
    """#1170: the stream's best candidate sits off the plate; sense re-reads a snap restricted to
    the plate and answers the ball on it, in one place."""
    cam = Camera(rig_of())
    xy, radius = (30.0, -20.0), 20.0
    picture = _picture(cam, xy, radius)
    _snap_of(picture, monkeypatch)
    got = realball.ball(_session(_sensor_with_off_plate_newest(cam, picture)))
    assert got.get("seen") and got.get("on_plate"), got
    assert np.hypot(got["xy_mm"][0] - xy[0], got["xy_mm"][1] - xy[1]) < 1.5, got


def test_sense_asks_for_the_plates_pose_under_the_runners_lock(monkeypatch):
    """The tick writes the history that pose is read from: no other thread can have the lock meanwhile."""
    cam, free = Camera(rig_of()), []
    picture = _picture(cam, (30.0, -20.0), 20.0)
    _snap_of(picture, monkeypatch)
    session = _session(_sensor_with_off_plate_newest(cam, picture))
    belief = session.host.belief

    def take() -> None:
        free.append(session.runner.lock.acquire(blocking=False))
        if free[-1]:
            session.runner.lock.release()

    def asked(t: float):
        other = threading.Thread(target=take, daemon=True)
        other.start()
        other.join(5.0)
        return belief(t)

    session.host.belief = asked
    assert realball.ball(session).get("on_plate") and free and not any(free), free


def test_sense_says_no_ball_when_only_an_off_plate_candidate_is_there(monkeypatch):
    """#1170: with no ball on the plate, the off-plate candidate alone is not a sighting."""
    cam = Camera(rig_of())
    R, x = pose_rotation(*POSE[3:]), CENTER + POSE[:3]
    under = x + R @ np.array([0.0, 0.0, cam.plate_top - 40.0])  # (the ball, hidden under the plate)
    picture = synth.render(cam, R, x, under, 20.0, synth.Imaging(), np.random.default_rng(1))
    _snap_of(picture, monkeypatch)
    from vision.detect import Detector

    feature = Detector(DetectorSpec(**cli.ball_gate(cam, 20.0)), cam.f, (cam.cx, cam.cy)).detect(picture)
    assert feature is not None  # (the plate's own feature, which the learned spot leaves out)
    got = realball.ball(_session(_sensor_with_off_plate_newest(cam, picture, spots=[(*feature.px, feature.d_px)])))
    assert got.get("seen") is False and "off the plate" in got.get("why", ""), got


def test_sense_says_camd_snap_failed_when_the_plate_reread_cannot_fetch_it(monkeypatch):
    """The off-plate re-read needs camd's /snap; when that fails the refusal names it, not the candidate."""
    cam = Camera(rig_of())
    R, x = pose_rotation(*POSE[3:]), CENTER + POSE[:3]
    under = x + R @ np.array([0.0, 0.0, cam.plate_top - 40.0])
    picture = synth.render(cam, R, x, under, 20.0, synth.Imaging(), np.random.default_rng(1))
    from vision.detect import Detector

    feature = Detector(DetectorSpec(**cli.ball_gate(cam, 20.0)), cam.f, (cam.cx, cam.cy)).detect(picture)
    assert feature is not None

    def down(path, timeout=3.0):
        raise OSError("camd is not answering")

    monkeypatch.setattr(camproxy, "fetch", down)
    got = realball.ball(_session(_sensor_with_off_plate_newest(cam, picture, spots=[(*feature.px, feature.d_px)])))
    assert got.get("seen") is False and "/snap" in got.get("why", "") and "camd is not answering" in got["why"], got


def test_sense_says_why_there_is_no_ball():
    remote = RemoteSensor(os.path.join(tempfile.mkdtemp(), "none.sock"), DetectorSpec(), 650.0, 1280, 960, lazy=True)
    sensor = RealSensor(remote, Camera(rig_of()), time.monotonic)
    got = realball.ball(_session(sensor))
    assert "FileNotFoundError" in got["why"], got
    assert remote.phase == "idle"
    assert realball.ball(session_stub()) == {"why": "this session has no camera"}
