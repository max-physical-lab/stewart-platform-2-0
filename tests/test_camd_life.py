"""The life of a ball stream whose first openings come in bunches and are opened again (vision/uvc.py open_source): camd as it is, its socket, its HTTP
face and the hub's own sensor, on a camera that takes time to open. The camera is one device: camd never has two of it open."""

from __future__ import annotations

import itertools
import os
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.error
import urllib.request
from collections.abc import Callable, Iterable, Iterator
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.served.realsensor import RealSensor
from tests.waiting import holds_within
from vision import camd, camd_http, camd_uds, uvc
from vision.detect import DetectorSpec
from vision.remote import RemoteSensor
from vision.source import CameraError, Grab, Source
from vision.target import Target

# camd's own threads run under these tests: one that dies fails its test, not only warns.
pytestmark = pytest.mark.filterwarnings("error::pytest.PytestUnhandledThreadExceptionWarning")

FAST = 120.0
BUNCHES = [0.045, 0.0006, 0.0006, 0.0006, 0.0006, 0.0083, 0.0083]  # s from frame to frame, over and over (#1999)
OPENING_S = 0.4
PICTURE = np.zeros((960, 1280), np.uint8)


class Device:
    """The camera. `bunched` says of each fast opening whether its frames come in bunches; opening number `fails_at` raises `why`."""

    def __init__(self, bunched: Iterable[bool] = (), fails_at: int = 0, why: str = "") -> None:
        self.bunched, self.fails_at, self.why = iter(bunched), fails_at, why
        self.lock = threading.Lock()
        self.openings = self.fast = self.now = self.most = (
            0  # (now: how many are open, `most` the most there ever were)
        )

    def __call__(self, _exposure_ms: float | None, fps: float) -> Stream:
        with self.lock:
            self.openings += 1
            nth, self.now = self.openings, self.now + 1
            self.fast += fps == FAST
            self.most = max(self.most, self.now)
            gaps = [1 / fps] if fps != FAST or not next(self.bunched, False) else BUNCHES
        time.sleep(OPENING_S)
        if nth == self.fails_at:
            raise CameraError(self.why)
        return Stream(self, gaps, fps)


class Stream(Source):
    def __init__(self, device: Device, gaps: list[float], fps: float) -> None:
        self.device, self.gaps, self.t, self.n = device, itertools.cycle(gaps), time.monotonic(), 0
        self.info = {"size": [1280, 960], "fourcc": "MJPG", "fps": fps, "source": "usb:0"}
        self.closed = threading.Event()

    def read(self, want: Callable[[], bool] | None = None) -> Grab | None:
        self.t += next(self.gaps)
        if self.closed.wait(max(0.0, self.t - time.monotonic())):
            return None
        self.n += 1
        return Grab(PICTURE if want is None or want() else None, self.t, None, self.n)

    def close(self) -> None:
        with self.device.lock:
            self.device.now -= not self.closed.is_set()
            self.closed.set()


class Bench:
    """One camd on `device`, and the hubs' sensors on it, each polled as a hub's loop polls it."""

    def __init__(self, device: Device) -> None:
        self.device = device
        rates = {"board": 30.0, "ball": FAST}
        self.camd = camd.Camd(lambda profile: uvc.open_source(device, 4.0, None, rates[profile]), Target())
        self.path = os.path.join(tempfile.mkdtemp(), "camd.sock")  # (short: a socket's path has about 104 bytes)
        self.socket = camd_uds.UdsServer(self.camd, self.path)
        threading.Thread(target=self.socket.serve, daemon=True).start()
        self.http = camd_http.ThreadingHTTPServer(
            ("127.0.0.1", 0), camd_http.make_handler(self.camd, threading.Semaphore(4))
        )
        threading.Thread(target=self.http.serve_forever, daemon=True).start()
        self.over = threading.Event()
        self.hubs: list[RealSensor] = []

    def hub(self) -> RealSensor:
        self.hubs.append(hub(self.path, self.over))
        return self.hubs[-1]

    def ask(self, what: str, method: str = "GET") -> int:
        url = f"http://127.0.0.1:{self.http.server_address[1]}{what}"
        try:
            with urllib.request.urlopen(urllib.request.Request(url, method=method), timeout=20) as answer:
                answer.read()
                return int(answer.status)
        except urllib.error.HTTPError as refused:
            return refused.code

    def at_rest(self) -> bool:
        """Nobody has the ball stream, and the camera is the board's again."""
        return self.camd.balls == 0 and self.camd.profile == "board" and self.device.now == 1

    def close(self) -> None:
        self.over.set()
        for sensor in self.hubs:
            sensor.close()
        self.http.shutdown()
        self.camd.src.close()


def hub(path: str, over: threading.Event) -> RealSensor:
    remote = RemoteSensor(path, DetectorSpec(), 650.0, 1280, 960, lazy=True)
    sensor = RealSensor(remote, cast(Any, None), time.monotonic)  # (no ray is asked for here)

    def polls() -> None:
        while not over.wait(0.005):
            sensor.poll()
            if sensor.fault is not None:
                sensor.unlinger()

    threading.Thread(target=polls, daemon=True).start()
    return sensor


@pytest.fixture
def bench(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Iterator[Callable[[Device], Bench]]:
    monkeypatch.setattr(camd, "OUT", tmp_path / "board")
    as_on_felix(monkeypatch)
    made: list[Bench] = []

    def make(device: Device) -> Bench:
        made.append(Bench(device))
        assert holds_within(lambda: made[-1].camd.t > 0 and os.path.exists(made[-1].path))
        return made[-1]

    yield make
    for each in made:
        each.close()


def as_on_felix(patch: pytest.MonkeyPatch) -> None:
    """The opener takes its macOS way, with no uvc-util to run."""
    patch.setattr(uvc, "sys", SimpleNamespace(platform="darwin"))
    patch.setattr(uvc, "apply", lambda *_: {"exposure_ms": 4.0})


def test_who_comes_as_the_last_one_leaves_gets_the_ball_stream(
    bench: Callable[[Device], Bench], monkeypatch: pytest.MonkeyPatch
) -> None:
    """The one leaving has found itself the last, and is giving the camera back to the board, when the next one subscribes."""
    b = bench(Device())
    first, second = b.hub(), b.hub()
    held = first.hold()
    assert first.wait_ready() is None
    opens, leaving = b.camd.open_src, threading.Event()

    def slowly(profile: str) -> Source:
        if profile == "board":
            leaving.set()
            time.sleep(0.5)
        return opens(profile)

    monkeypatch.setattr(b.camd, "open_src", slowly)
    held.release()
    assert leaving.wait(5)
    held = second.hold()
    assert second.wait_ready() is None
    seen = second.frames
    assert holds_within(lambda: second.frames > seen + 100) and b.camd.profile == "ball"
    held.release()
    assert holds_within(b.at_rest) and b.device.most == 1


@pytest.mark.parametrize(("ask", "code"), [("/profile?name=board", 409), ("/record?name=c&mode=plate&seconds=1", 201)])
def test_nothing_asked_of_camd_opens_a_second_camera_or_records_one_that_is_away_or_takes_it_from_its_reader(
    bench: Callable[[Device], Bench], ask: str, code: int
) -> None:
    b = bench(Device([True] * (uvc.REOPENS + 1)))
    sensor = b.hub()
    held = sensor.hold()
    assert holds_within(lambda: b.device.fast == 1)
    assert b.ask(ask, "POST") == code
    assert b.device.fast == uvc.REOPENS + 1 and b.device.most == 1  # (it was answered when the openings were over)
    assert sensor.wait_ready() is None
    seen = sensor.frames
    assert holds_within(lambda: sensor.frames > seen + 100) and b.camd.profile == "ball"
    held.release()
    b.ask("/stop", "POST")
    assert holds_within(b.at_rest) and b.device.most == 1


def test_a_film_that_ends_under_the_next_trial_leaves_it_its_camera(bench: Callable[[Device], Bench]) -> None:
    """#2016: the first trial leaves while its film still runs, and the next one has the camera when the film ends."""
    b = bench(Device())
    sensor = b.hub()
    held = sensor.hold()
    assert sensor.wait_ready() is None
    assert b.ask("/record?name=v&mode=video&seconds=60", "POST") == 201
    held.release()
    assert holds_within(lambda: b.camd.home == "board")
    held = sensor.hold()
    assert sensor.wait_ready() is None
    assert b.ask("/stop?mode=video", "POST") == 200
    seen = sensor.frames
    assert holds_within(lambda: sensor.frames > seen + 100) and sensor.fault is None
    assert b.camd.profile == "ball" and b.device.fast == 1
    held.release()
    assert holds_within(b.at_rest)


def test_who_subscribes_to_a_camera_that_does_not_open_is_told_why(bench: Callable[[Device], Bench]) -> None:
    b = bench(Device(fails_at=2, why="no 1280x960 camera"))
    for sensor in (b.hub(), b.hub()):  # (the one whose opening failed, and one that comes after)
        held = sensor.hold()
        assert "no 1280x960 camera" in (sensor.wait_ready() or "")
        held.release()
    assert b.camd.balls == 0 and b.device.openings == 2


def test_camd_answers_while_it_opens_again_and_again(bench: Callable[[Device], Bench]) -> None:
    b = bench(Device([True] * (uvc.REOPENS + 1)))
    sensor, answered = b.hub(), set[int]()
    held = sensor.hold()
    while sensor.state != "live":
        nth = b.device.fast
        assert b.ask("/status") == 200 and b.ask(f"/detections?since={b.camd.seq}&wait=0.02") == 200
        if nth == b.device.fast:
            answered.add(nth)
    assert answered >= set(range(1, uvc.REOPENS + 2)), "both answers within each of the openings"
    held.release()
    assert holds_within(b.at_rest)


@pytest.mark.parametrize("why", ["no 1280x960 camera", "the exposure was not taken"])
def test_a_camera_that_does_not_come_back_from_a_reopening_ends_camd_and_the_next_one_serves(
    tmp_path: Path, why: str
) -> None:
    """A camd process, started again as Terminal's loop does. The first one's ball stream comes in bunches and its next opening fails."""
    state, over = Path(tempfile.mkdtemp()), threading.Event()
    (state / "run").mkdir()
    path = state / "run" / "camd.sock"
    env = {**os.environ, "SP2_STATE_DIR": str(state)}

    def camd_runs(fault: str) -> subprocess.Popen[bytes]:
        with open(tmp_path / "log", "ab") as log:
            daemon = subprocess.Popen(
                [sys.executable, "-m", "tests.test_camd_life", fault], env=env, stdout=log, stderr=log
            )
        assert holds_within(lambda: _answers(path), 60.0), (tmp_path / "log").read_text()
        return daemon

    daemon = camd_runs(why)
    try:
        sensor = hub(str(path), over)
        held = sensor.hold()
        assert sensor.wait_ready() is not None
        assert daemon.wait(20) == camd.EXIT_DEAD and why in (tmp_path / "log").read_text()
        held.release()
        daemon = camd_runs("")
        held = sensor.hold()
        assert sensor.wait_ready() is None and holds_within(lambda: sensor.frames > 60)
        held.release()
        over.set()
        sensor.close()
    finally:
        over.set()
        daemon.kill()


def _answers(path: Path) -> bool:
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as s:
        return s.connect_ex(str(path)) == 0


def _daemon(fault: str) -> None:
    """camd's own `main` on a Device; with `fault`, the opening after the first ball stream's fails with it."""
    patch, device = pytest.MonkeyPatch(), Device([bool(fault)], fails_at=3 if "camera" in fault else 0, why=fault)

    def exposure(*_: object) -> dict[str, float]:
        if device.openings == 3 and "exposure" in fault:
            raise uvc.UvcError(fault)
        return {"exposure_ms": 4.0}

    as_on_felix(patch)
    patch.setattr(uvc, "apply", exposure)
    patch.setattr(camd, "open_camera_quiet", device)
    patch.setattr(sys, "argv", ["camd", "--port", "0", "--ball-exposure-ms", "4"])
    camd.main()


if __name__ == "__main__":
    _daemon(sys.argv[1])
