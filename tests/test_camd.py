"""vision/camd.py, vision/camd_http.py, vision/tap.py: the supervised daemon on a fake camera (no camera, no felix, no hardware)."""

import json
import math
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer

import numpy as np
import pytest

from vision import camd, camd_http
from vision.source import CameraError, Grab, Source
from vision.tap import TapSource
from vision.target import Target


class FakeSrc(Source):
    """A scripted camera: each read() pops the next item (a Grab, None, or an exception to raise); when the script runs out it
    blocks like a live camera with no frames, until close()."""

    info = {"size": [1280, 960], "fourcc": "MJPG", "fps": 30.0}

    def __init__(self, script=(), pace: float = 0.0):
        self.script, self.pace, self.stop = list(script), pace, threading.Event()

    def read(self):
        if self.script:
            item = self.script.pop(0)
            if isinstance(item, Exception):
                raise item
            time.sleep(self.pace)
            return item
        self.stop.wait()
        return None

    def close(self):
        self.stop.set()


def frame(i: int = 0) -> Grab:
    return Grab(np.zeros((960, 1280), np.uint8), time.monotonic(), None, i)


def wait_for(pred, s: float = 2.0) -> bool:
    end = time.monotonic() + s
    while time.monotonic() < end:
        if pred():
            return True
        time.sleep(0.01)
    return False


@pytest.fixture
def out(tmp_path, monkeypatch):
    monkeypatch.setattr(camd, "OUT", tmp_path / "board")
    return tmp_path / "board"


def test_grab_failure_reports_dead_and_exits():
    d = camd.Camd(lambda p: FakeSrc([CameraError("unplugged")]), Target())
    assert wait_for(lambda: d.health()["camera"] == "dead", 1.0)
    assert d.exit == camd.EXIT_DEAD and "unplugged" in d.health()["error"]


def test_five_empty_reads_end_the_stream_as_dead():
    d = camd.Camd(lambda p: FakeSrc([None] * 5), Target())
    assert wait_for(lambda: d.health()["camera"] == "dead", 1.0) and d.exit == camd.EXIT_DEAD


def test_board_head_survives_a_detector_exception(monkeypatch):
    seen, real = [], camd.detect

    def flaky(target, img, det=None):
        seen.append(1)
        if len(seen) == 1:
            raise RuntimeError("detector broke once")
        return real(target, img, det)

    monkeypatch.setattr(camd, "detect", flaky)
    d = camd.Camd(lambda p: FakeSrc([frame(0), frame(1), frame(2)], pace=0.25), Target())
    d.watched = time.monotonic() + 3.0  # watched: detection at max_fps, so each 0.25 s frame is detected
    assert wait_for(lambda: len(seen) >= 2 and d.health()["errors"] == 1, 2.0)
    assert d.health()["camera"] == "ok" and len(seen) >= 2


def test_record_seconds_bounded(out):
    d = camd.Camd(lambda p: FakeSrc(), Target())
    for bad in (math.nan, math.inf, 0, 601):
        with pytest.raises(camd.BadRequest):
            d.record("s1", "plate", bad)
    assert d.record("s600", "plate", 600)["ok"]
    d.stop()


def test_rows_carry_mono_and_no_legs_state(out):
    d = camd.Camd(lambda p: FakeSrc(), Target())
    d.record("rows", "plate", 60)
    d._log(np.zeros((960, 1280), np.uint8), 1.0, np.array([3, 4]), np.array([[1.0, 2.0], [3.0, 4.0]]))
    d.stop()
    row = json.loads((out / "rows" / "rows.jsonl").read_text())
    assert "theta" not in row and row["mono"] == 1.0 and row["ids"] == [3, 4] and "wall" in row


def test_two_taps_never_block_each_other():
    """A consumer that never reads does not slow the grab: put() never waits, and the reader still gets every frame."""
    idle, busy = TapSource({}), TapSource({})
    got = 0
    for i in range(30):
        idle.put(frame(i))
        busy.put(frame(i))
        got += busy.read() is not None
    assert got >= 25


def test_profile_switch_refused_while_recording(out):
    d = camd.Camd(lambda p: FakeSrc(), Target())
    d.record("busy", "plate", 60)
    with pytest.raises(camd.Busy):
        d.set_profile("ball")
    d.stop()


def call_on(server, path: str, method: str = "GET") -> int:
    req = urllib.request.Request(f"http://127.0.0.1:{server.server_address[1]}{path}", method=method, data=b"" if method == "POST" else None)
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def test_http_status_codes(out):
    live = camd.Camd(lambda p: FakeSrc(), Target())
    dead = camd.Camd(lambda p: FakeSrc([CameraError("gone")]), Target())
    assert wait_for(lambda: dead.health()["camera"] == "dead", 1.0)
    server = ThreadingHTTPServer(("127.0.0.1", 0), camd_http.make_handler(live, threading.Semaphore(2)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"

    def call(method, path):
        req = urllib.request.Request(base + path, method=method, data=b"" if method == "POST" else None)
        try:
            with urllib.request.urlopen(req, timeout=5) as r:
                return r.status
        except urllib.error.HTTPError as e:
            return e.code

    try:
        assert call("GET", "/status") == 200
        assert call("GET", "/snap") == 503  # no frame yet
        assert call("POST", "/record?name=r1&mode=plate&seconds=60") == 201
        assert call("POST", "/record?name=r2&mode=plate&seconds=60") == 409  # one at a time
        assert call("POST", "/record?name=a%20b&mode=plate&seconds=60") == 400  # a bad name is refused before "busy"
        assert call("GET", "/record?name=r3") == 405
        assert call("POST", "/stop") == 200
        assert call("GET", "/nope") == 404
        dead_server = ThreadingHTTPServer(("127.0.0.1", 0), camd_http.make_handler(dead, threading.Semaphore(2)))
        threading.Thread(target=dead_server.serve_forever, daemon=True).start()
        assert call_on(dead_server, "/status") == 503  # a dead camera's status says so
        dead_server.shutdown()
    finally:
        server.shutdown()
        live.src.close()
        dead.src.close()
