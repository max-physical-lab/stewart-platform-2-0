"""`sense`'s ball over the camera path balance uses: camd's real ball head on a rendered picture (a ball of known place and size on a tilted
plate), the hub's lazy subscription, the frame taken in by a tick-like poll and projected on the plate."""

import os
import tempfile
import threading
import time
from types import SimpleNamespace

import numpy as np
import pytest

from core.rig import rig_of
from host.served import realball
from host.served.realsensor import RealSensor
from hw.camera import Camera
from kin.crank import pose_rotation
from tests.livestub import runner_stub, session_stub
from tests.test_camd import FakeSrc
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


def _picture(cam: Camera, xy, radius: float) -> np.ndarray:
    R, x = pose_rotation(*POSE[3:]), CENTER + POSE[:3]
    ball = x + R @ np.array([*xy, cam.plate_top + radius])
    return synth.render(cam, R, x, ball, radius, synth.Imaging(), np.random.default_rng(1))


def _session(sensor: RealSensor) -> SimpleNamespace:
    """What `ball` reads of a session: its sensor, its clock, the plate as the host believes it (drives on)."""
    host = SimpleNamespace(power="on", belief=lambda _t: (pose_rotation(*POSE[3:]), CENTER + POSE[:3]))
    return session_stub(runner=runner_stub(sensor=sensor), clock=SimpleNamespace(now=time.monotonic), host=host)


def _ask(picture: np.ndarray, cam: Camera, tmp_path, monkeypatch) -> tuple[dict, RemoteSensor]:
    """`ball` against a camd showing `picture`, the sensor built as the session builds it, polled as the tick polls it."""
    monkeypatch.setattr(camd, "OUT", tmp_path / "board")
    d = camd.Camd(lambda _p: Still(picture), Target())
    path = os.path.join(tempfile.mkdtemp(), "camd.sock")  # short: AF_UNIX paths are capped near 104 bytes
    threading.Thread(target=camd_uds.UdsServer(d, path).serve, daemon=True).start()
    assert holds_within(lambda: os.path.exists(path))
    remote = cli.sensor(f"camd:{path}", cam, lazy=True, **cli.ball_gate(cam, 20.0))
    assert isinstance(remote, RemoteSensor)
    sensor, done = RealSensor(remote, cam, time.monotonic), threading.Event()

    def tick() -> None:
        while not done.is_set():
            sensor.poll()
            time.sleep(0.00125)

    ticking = threading.Thread(target=tick, daemon=True)
    ticking.start()
    try:
        return realball.ball(_session(sensor)), remote
    finally:
        done.set()
        ticking.join(5.0)
        remote.stop()
        d.src.close()


@pytest.mark.parametrize("xy, radius", [((30.0, -20.0), 20.0), ((-25.0, 35.0), 27.0)])
def test_sense_reads_the_ball_through_camd_and_leaves_no_subscription(tmp_path, monkeypatch, xy, radius):
    cam = Camera(rig_of())
    got, remote = _ask(_picture(cam, xy, radius), cam, tmp_path, monkeypatch)
    assert got.get("seen") and "why" not in got, got
    assert np.hypot(got["xy_mm"][0] - xy[0], got["xy_mm"][1] - xy[1]) < 1.5, got
    assert abs(got["radius_mm"] - radius) < 1.5 and got["on_plate"], got
    assert got["conf"] >= 0.5 and 0 <= got["age_ms"] < 1000 and got["t"] > 0, got
    assert remote.phase == "idle" and remote.n["opened"] == 1  # (held for the read only: camd is back at the board profile)


def test_sense_says_why_there_is_no_ball():
    remote = RemoteSensor(os.path.join(tempfile.mkdtemp(), "none.sock"), DetectorSpec(), 650.0, 1280, 960, lazy=True)
    sensor = RealSensor(remote, Camera(rig_of()), time.monotonic)
    got = realball.ball(_session(sensor))
    assert "FileNotFoundError" in got["why"], got
    assert remote.phase == "idle"
    assert realball.ball(session_stub()) == {"why": "this session has no camera"}
