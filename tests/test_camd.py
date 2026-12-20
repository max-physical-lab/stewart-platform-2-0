"""vision/camd.py, vision/camd_http.py, vision/tap.py: the supervised daemon on a fake camera (no camera, no felix, no hardware)."""

import io
import json
import math
import subprocess
import threading
import time
import urllib.error
import urllib.request
from http.server import ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from core import paths
from vision import camd, camd_http
from vision.source import CameraError, Grab, Source
from vision.tap import TapSource
from vision.target import Target
from tests.waiting import holds_within


class FakeSrc(Source):
    """A scripted camera: each read() pops the next item (a Grab, None, or an exception to raise); when the script runs out it
    blocks like a live camera with no frames, until close()."""

    info = {"size": [1280, 960], "fourcc": "MJPG", "fps": 30.0}

    def __init__(self, script=(), pace: float = 0.0):
        self.script, self.pace, self.stop = list(script), pace, threading.Event()

    def read(self, want=None):  # (every frame is decoded: `want` is not asked)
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


class LiveSrc(FakeSrc):
    """A camera at 50 fps: each frame's arrival is stamped when it is read (FakeSrc's frames carry their construction time)."""

    def read(self, want=None):
        if self.stop.wait(0.02):
            return None
        return Grab(np.zeros((960, 1280), np.uint8), time.monotonic(), None, 0)


def frame(i: int = 0) -> Grab:
    return Grab(np.zeros((960, 1280), np.uint8), time.monotonic(), None, i)


@pytest.fixture
def out(tmp_path, monkeypatch):
    monkeypatch.setattr(camd, "OUT", tmp_path / "board")
    return tmp_path / "board"


def test_grab_failure_reports_dead_and_exits():
    d = camd.Camd(lambda p: FakeSrc([CameraError("unplugged")]), Target())
    assert holds_within(lambda: d.health()["camera"] == "dead", 1.0)
    assert d.exit == camd.EXIT_DEAD and "unplugged" in d.health()["error"]


def test_status_counts_the_corners_that_are_printed():
    from vision.plate import PLATE_TARGET

    assert (
        camd.Camd(lambda p: FakeSrc(), PLATE_TARGET).health()["of"] == 137
    )  # a plate board prints 137 of its 289 corners
    assert camd.Camd(lambda p: FakeSrc(), Target()).health()["of"] == 88


def test_five_empty_reads_end_the_stream_as_dead():
    d = camd.Camd(lambda p: FakeSrc([None] * 5), Target())
    assert holds_within(lambda: d.health()["camera"] == "dead", 1.0) and d.exit == camd.EXIT_DEAD


def test_a_color_frame_is_normalized_once_before_detection(monkeypatch):
    bgr = np.full((24, 32, 3), [20, 40, 100], dtype=np.uint8)
    gray = camd.gray
    expected = gray(bgr)
    calls = []

    def observed(img):
        calls.append(img.ndim)
        return gray(img)

    monkeypatch.setattr(camd, "gray", observed)
    d = camd.Camd(lambda p: FakeSrc([Grab(bgr, time.monotonic(), None, 1)]), Target())
    try:
        assert holds_within(lambda: d.health()["detections"] == 1, 2.0), d.health()
        assert d.health()["errors"] == 0
        assert d.frame is not None and np.array_equal(d.frame, expected)
        assert calls == [3]
    finally:
        d.src.close()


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
    assert holds_within(lambda: len(seen) >= 2 and d.health()["errors"] == 1, 2.0)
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
    d.log_frame(np.zeros((960, 1280), np.uint8), 1.0, np.array([3, 4]), np.array([[1.0, 2.0], [3.0, 4.0]]))
    d.stop()
    row = json.loads((out / "rows" / "rows.jsonl").read_text())
    assert "theta" not in row and row["mono"] == 1.0 and row["ids"] == [3, 4] and "wall" in row


def test_frame_age_runs_from_capture_when_the_driver_stamps_and_names_its_stamp():
    d = camd.Camd(lambda p: FakeSrc(), Target())
    empty = d.health()["frame_age_ms"]
    assert empty["n"] == 0 and empty["p99"] is None and empty["stamp"] is None and empty["upper_bound_ms"] is None
    d.note_frame(Grab(None, 99.98, 99.90, 1), 100.0)  # driver stamp: captured 100 ms before detection
    d.note_frame(Grab(None, 99.99, None, 2), 100.0)  # no driver stamp: receipt 10 ms before, the exposure not in it
    age = d.health()["frame_age_ms"]
    assert age["n"] == 2 and age["stamp"] == "mixed"
    assert age["max"] == pytest.approx(100.0) and age["p50"] == pytest.approx(55.0)
    # mixed is not a driver stamp: the receipt max is only a lower bound, and no upper bound exists while buffering is unmeasured
    assert age["lower_bound_ms"] == pytest.approx(100.0) and age["upper_bound_ms"] is None
    d.stop()


def test_a_host_stamp_gets_an_upper_bound_only_with_buffering_measured():
    assert camd.frame_age_bound("host", 100.0, 4.0, 1000 / 30, None)["upper_bound_ms"] is None
    b = camd.frame_age_bound("host", 100.0, 4.0, 1000 / 30, 5.0)
    assert b["upper_bound_ms"] == pytest.approx(100.0 + 4.0 + 1000 / 30 + 5.0, abs=0.01)
    assert camd.frame_age_bound("driver", 40.0, 4.0, 1000 / 30)["upper_bound_ms"] == pytest.approx(40.0)
    assert camd.frame_age_bound(None, None, None, None)["upper_bound_ms"] is None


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


def test_calibration_profile_owns_the_camera_until_board_is_restored(out):
    opened = []

    def camera(profile):
        opened.append(profile)
        return FakeSrc()

    d = camd.Camd(camera, Target())
    preview = d.tap()
    try:
        assert d.set_profile("calibration")["ok"]
        with pytest.raises(camd.Busy, match="calibration"):
            d.set_profile("ball")
        with pytest.raises(camd.Busy, match="calibration"):
            d.record("during-calibration", "plate", 10)
        assert d.set_profile("board")["ok"]
        assert opened == ["board", "calibration", "board"]
    finally:
        d.untap(preview)
        d.src.close()


def test_status_names_the_commit_it_runs(out):
    """deploy-felix.sh polls camd's /status for the sha it staged (ops.json probe /status): the 12 hex digits of HEAD, as the host reports."""
    d = camd.Camd(lambda p: FakeSrc(), Target())
    head = subprocess.run(
        ["git", "-C", str(camd.__file__).rsplit("/vision/", 1)[0], "rev-parse", "--short=12", "HEAD"],
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert d.health()["sha"] == head
    d.stop()


def test_status_says_when_camd_is_not_the_release_deployed_with_the_real_hub(out, tmp_path, monkeypatch):
    """#1190: camd ran the main checkout's code under a REAL deploy of another commit, and only a person comparing two shas saw it."""
    table = json.loads((paths.ROOT / "deploy" / "ops.json").read_text()) | {"deploy_dir": str(tmp_path)}
    (tmp_path / "ops.json").write_text(json.dumps(table))
    (tmp_path / "sp2-abc123456789").mkdir()
    real = tmp_path / "real"
    real.symlink_to("sp2-abc123456789")
    monkeypatch.setenv("SP2_ENDPOINTS", str(tmp_path / "ops.json"))
    paths.endpoints.cache_clear()
    d = camd.Camd(lambda p: FakeSrc(), Target())
    try:
        monkeypatch.delenv("SP2_SERVICE", raising=False)
        assert d.health()["wrong_release"] is None  # (a hand run: nothing was deployed for it)
        monkeypatch.setenv("SP2_SERVICE", "camd")
        assert "sp2-abc123456789" in d.health()["wrong_release"]
        real.unlink()
        real.symlink_to(paths.ROOT)
        assert d.health()["wrong_release"] is None
    finally:
        d.stop()
        paths.endpoints.cache_clear()


def call_on(server, path: str, method: str = "GET") -> int:
    req = urllib.request.Request(
        f"http://127.0.0.1:{server.server_address[1]}{path}", method=method, data=b"" if method == "POST" else None
    )
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status
    except urllib.error.HTTPError as e:
        return e.code


def test_http_status_codes(out):
    live = camd.Camd(lambda p: FakeSrc(), Target())
    dead = camd.Camd(lambda p: FakeSrc([CameraError("gone")]), Target())
    assert holds_within(lambda: dead.health()["camera"] == "dead", 1.0)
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


def test_http_stream_with_the_hubs_query_serves_frames_and_frees_its_slot(out):
    """The hub's proxy asks /stream?fps=10&w=640 (host/camera/camproxy.py STREAM_QUERY): a frame part comes, and a client that leaves gives its
    slot back (12-07: parse_qs's lists reached float() and every stream ended in a TypeError, the Camera card "every stream slot is taken")."""
    live = camd.Camd(lambda p: LiveSrc(), Target())
    slots = threading.Semaphore(1)  # one slot: a second stream is served only when the first gave it back
    server = ThreadingHTTPServer(("127.0.0.1", 0), camd_http.make_handler(live, slots))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    base = f"http://127.0.0.1:{server.server_address[1]}"
    try:
        for _ in range(2):
            with urllib.request.urlopen(base + "/stream?fps=10&w=640", timeout=5) as r:
                assert r.status == 200 and r.headers["Content-Type"].startswith("multipart/x-mixed-replace")
                assert r.read(64).startswith(b"--frame\r\nContent-Type: image/jpeg")
            assert holds_within(
                lambda: slots.acquire(blocking=False) and (slots.release() or True), 5.0
            )  # the slot came back
        assert call_on(server, "/stream?fps=abc") == 400
        assert call_on(server, "/stream?fps=0") == 400
    finally:
        server.shutdown()
        live.src.close()


@pytest.mark.timing  # a latency claim: the next frame answers an ask within its period (a speed; oscar's clock)
def test_asked_detection_is_the_next_frame_not_a_stale_one(out):
    """After idle (detection at 1 Hz) an ask is answered by the next frame the camera makes: no 1 s wait, no frame from before."""
    d = camd.Camd(lambda p: LiveSrc(), Target())
    assert holds_within(lambda: d.seq >= 1, 2.0)
    time.sleep(1.2)  # idle: the next detection is due up to 1 s away
    head = d.detections(None)["head"]
    t0 = time.monotonic()
    got = d.detections(head, wait=1.0)
    assert got["dets"] and got["dets"][0]["seq"] == head + 1
    # 1.0 s: the idle detection wait (vision/camd.py, the 1 s idle period). The next frame (LiveSrc: 50 fps, 20 ms) is far under it.
    assert time.monotonic() - t0 < 1.0 and got["dets"][0]["mono"] >= t0 - 0.05
    d.src.close()


def test_detections_since_head_gap_and_bounds(out, monkeypatch):
    monkeypatch.setattr(camd, "DET_KEEP", 5)
    d = camd.Camd(lambda p: FakeSrc([frame(i) for i in range(400)], pace=0.01), Target())
    d.watched = time.monotonic() + 3.0
    assert holds_within(lambda: d.seq >= 12, 3.0)
    got = d.detections(0)
    assert len(got["dets"]) == 5 and got["gap"] == d.seq - 5 and got["dets"][-1]["seq"] == got["head"]
    assert d.detections(None) == {"head": d.seq, "gap": 0, "dets": []}
    with pytest.raises(camd.BadRequest):
        d.detections(got["head"] + 1)
    with pytest.raises(camd.BadRequest):
        d.detections(got["head"], wait=camd.WAIT_MAX + 1)
    d.src.close()


def test_http_detections_route(out):
    d = camd.Camd(lambda p: FakeSrc([frame(i) for i in range(50)], pace=0.02), Target())
    assert holds_within(lambda: d.seq >= 1, 2.0)
    server = ThreadingHTTPServer(("127.0.0.1", 0), camd_http.make_handler(d, threading.Semaphore(2)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        assert call_on(server, "/detections") == 200
        assert call_on(server, "/detections?since=0&wait=0") == 200
        assert call_on(server, "/detections?since=x") == 400
        assert call_on(server, "/detections?since=0&wait=9") == 400
        assert call_on(server, "/frame") == 404  # superseded by /detections
    finally:
        server.shutdown()
        d.src.close()


def _asks_without_pause(max_fps: float = 10.0, secs: float = 1.5) -> tuple[int, float]:
    """(frames detected, wall s the asking took) for a consumer that asks again at once, for `secs` s, on a camera giving 50 frames a second."""
    src = LiveSrc()
    d = camd.Camd(lambda p: src, Target(), max_fps=max_fps)
    head = d.detections()["head"]
    t0 = time.monotonic()
    while time.monotonic() - t0 < secs:
        d.detections(head, 0.02)
    took = time.monotonic() - t0
    n = d.detections()["head"] - head
    src.close()
    return n, took


class CountingLive(LiveSrc):
    def __init__(self) -> None:
        super().__init__()
        self.reads = 0

    def read(self, want=None):
        self.reads += 1
        return super().read(want)


def test_the_grab_thread_waits_at_idle_instead_of_draining_the_camera():
    """#550 follow-up: at idle (nobody recording/watching/snapping, no stream tap) the grab thread
    waits GRAB_IDLE_S between reads instead of draining the camera at its full rate -- the frame
    delivery itself (30/s at the board profile) was the remaining idle CPU on felix after the
    detection cadence was cut. A watching ask (wake) ends the wait and grabbing resumes."""
    src = CountingLive()
    d = camd.Camd(lambda p: src, Target())
    try:
        time.sleep(1.0)
        assert src.reads <= 5, src.reads  # (a 50 fps camera drained at once: ~50 reads)
        d.detections()  # (watch: busy again)
        time.sleep(0.1)
        n0 = src.reads
        time.sleep(0.3)
        assert src.reads - n0 > 3, src.reads  # (grabbing at the camera rate again)
    finally:
        src.close()


def test_a_consumer_that_asks_without_pause_does_not_get_every_frame():
    """Each /detections ask wakes the head (the 1 s idle wait ends), but the spacing of max_fps holds: a stream that asked without pause
    had every frame detected (25/s at a 15 asked, 11-30: the CPU budget the rate is for, gone). Detections are spaced >= 1/max_fps, so the
    count is at most the asking's own wall time at 10/s, whatever the load (a loaded computer detects fewer, never more)."""
    n, took = _asks_without_pause()
    assert n <= 10.0 * took + 2, (n, took)  # the camera gives 50/s: every frame would be 5 times this


class _FakeClock:
    """camd's clock for one test (vision/camd.py reads time.monotonic and time.time): the test sets `now`, so a count of detections does
    not depend on how fast this computer runs the detector (#549)."""

    def __init__(self) -> None:
        self.now = 0.0

    def monotonic(self) -> float:
        return self.now

    def time(self) -> float:
        return self.now


def _detections_on_a_fake_clock(
    monkeypatch, cam_fps: int, max_fps: float, asks: bool = True, secs: float = 1.5, ask_from: float = 0.0
) -> int:
    """Detections the head makes for a camera at `cam_fps` in `secs` s of the fake clock. The head's own loop (`_work`) runs on this thread,
    one frame per 1/cam_fps s; a consumer that never pauses asks before every frame (the real /detections call, wait 0) when `asks`, from
    `ask_from` s on (before that the head idles at 1 a second). Frame times are k / cam_fps: exact in binary, so the spacing 1/max_fps of
    the rate is exact too."""
    clock = _FakeClock()
    monkeypatch.setattr(camd, "time", clock)
    d = camd.Camd(
        lambda p: FakeSrc(), Target(), max_fps=max_fps
    )  # its own threads wait for a camera that sends no frame
    img = np.zeros((960, 1280), np.uint8)

    class Camera(TapSource):  # the tap _work reads: each read is the next camera frame, on the fake clock
        def __init__(self) -> None:
            super().__init__(d.src.info)
            self.k = 0

        def read(self, want=None):  # (the tap's `want` is not asked here: the head decodes what it detects)
            if self.k >= round(secs * cam_fps):
                return None
            clock.now = self.k / cam_fps
            self.k += 1
            if asks and clock.now >= ask_from:
                d.detections(d.seq, 0.0)
            return Grab(img, clock.now, None, self.k)

    d.work(Camera())
    d.src.close()
    return d.seq


def test_a_consumer_that_asks_without_pause_gets_max_fps(monkeypatch):
    """A camera at 64 frames a second and a consumer that asks before every frame: detection runs at max_fps, 8 a second (12 in 1.5 s, one
    per 1/8 s), not at the 1 s idle rate and not at every frame. On a fake clock, so the count holds on a loaded computer."""
    assert _detections_on_a_fake_clock(monkeypatch, cam_fps=64, max_fps=8.0) == 12


def test_a_consumer_is_never_throttled_below_what_the_camera_gives(monkeypatch):
    """A camera slower than max_fps (4 a second, max 8): a consumer that never pauses gets every frame (6 in 1.5 s)."""
    assert _detections_on_a_fake_clock(monkeypatch, cam_fps=4, max_fps=8.0) == 6


def test_without_asks_the_head_runs_at_the_idle_rate(monkeypatch):
    """The asks are what raise the rate: a consumer that never asks gets one detection per IDLE_S
    (frames at 0 s only in 1.5 s; #550: the idle search at 1/s was the idle CPU even at half size)."""
    assert _detections_on_a_fake_clock(monkeypatch, cam_fps=64, max_fps=8.0, asks=False) == 1


def test_a_consumer_that_starts_asking_mid_idle_gets_max_fps_from_its_first_ask(monkeypatch):
    """The ask ends the head's 1 s idle wait (the wake): asking from 0.5 s, in the middle of that wait, detects at once and then at max_fps:
    1 idle detection at 0 s and 8 from 0.5 s (9 in 1.5 s). Without the wake the first asked detection waits for the idle wait to end at
    1.0 s, which is 5 in all."""
    assert _detections_on_a_fake_clock(monkeypatch, cam_fps=64, max_fps=8.0, ask_from=0.5) == 9


@pytest.mark.timing  # a rate claim on this computer's clock: the no-pause consumer gets 10 detections a second (a speed: a loaded computer detected 7 in 1.5 s, #378; oscar's clock)
def test_a_consumer_that_asks_without_pause_reaches_10_a_second_on_the_wall_clock():
    n, took = _asks_without_pause()
    assert n >= 10, (n, took)  # 1.5 s at 10/s


def raw_call(server, method: str, path: str, headers: dict) -> int:
    """A request with its own Host and Origin (urllib sets Host itself): the host rule sees exactly these."""
    import http.client

    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=5)
    conn.putrequest(method, path, skip_host=True, skip_accept_encoding=True)
    for k, v in headers.items():
        conn.putheader(k, v)
    conn.endheaders()
    status = conn.getresponse().status
    conn.close()
    return status


def test_http_host_and_origin_rule(out):
    """camd binds loopback, but a page in the browser on this machine can still send a cross-site POST (no preflight), and a
    DNS-rebound page names a host of its own: both are refused (hwc/serve/access.py's rule), before any camera action."""
    d = camd.Camd(lambda p: FakeSrc(), Target())
    server = ThreadingHTTPServer(("127.0.0.1", 0), camd_http.make_handler(d, threading.Semaphore(2)))
    threading.Thread(target=server.serve_forever, daemon=True).start()
    own = f"127.0.0.1:{server.server_address[1]}"
    try:
        assert (
            raw_call(
                server, "POST", "/record?name=x1&mode=plate&seconds=60", {"Host": own, "Origin": "http://evil.example"}
            )
            == 403
        )
        assert raw_call(server, "POST", "/record?name=x1&mode=plate&seconds=60", {"Host": "evil.example"}) == 403
        assert raw_call(server, "GET", "/status", {"Host": "evil.example"}) == 403  # a DNS-rebound read is refused too
        assert (
            raw_call(server, "POST", "/record?name=x1&mode=plate&seconds=60", {"Host": own}) == 201
        )  # refusals did not record
        assert (
            raw_call(server, "POST", "/stop", {"Host": own, "Origin": f"http://{own}"}) == 200
        )  # its own page's origin is let in
        assert (
            raw_call(server, "POST", "/stop", {"Host": own, "Origin": "null"}) == 403
        )  # sandboxed or opaque origins are not its own
    finally:
        server.shutdown()
        d.src.close()


def test_only_the_hubs_allow_list_reaches_camd_from_another_address(monkeypatch):
    """camd's guard is the hubs' (hwc.serve.access): bound anywhere but loopback it lets in this machine and SP2_ALLOW, any other peer is a 403.
    The deployed one binds loopback (#1207: other machines reach the camera through the hub)."""
    made = []
    monkeypatch.setattr(
        camd_http,
        "ThreadingHTTPServer",
        lambda at, handler: made.append((at, handler)) or SimpleNamespace(serve_forever=lambda: None),
    )
    monkeypatch.setenv("SP2_ALLOW", "100.79.106.79")
    camd_http.serve(cast(Any, None), "100.118.39.104", 8751)
    ((at, handler),) = made
    assert at == ("100.118.39.104", 8751)

    def answer(peer: str, host: str = "100.118.39.104:8751") -> bytes:
        out = io.BytesIO()
        ask = SimpleNamespace(
            makefile=lambda *a: io.BytesIO(f"GET /nope HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode())
        )
        ask.sendall, ask.settimeout = out.write, lambda s: None
        handler(ask, (peer, 5), None)
        return out.getvalue().split(b"\r\n")[0].split()[1]

    assert answer("100.79.106.79") == b"404"  # oscar: let in (the path is unknown)
    assert answer("100.118.39.104") == b"404" and answer("127.0.0.1", "127.0.0.1:8751") == b"404"
    assert answer("100.64.0.9") == b"403" and answer("192.168.50.7") == b"403"  # another tailnet device, the LAN
    assert answer("100.79.106.79", "evil.example") == b"403"


def test_run_as_a_module_the_daemon_is_the_imported_modules_whose_errors_its_http_face_catches(monkeypatch):
    """`python -m vision.camd` runs camd.py as __main__: a second copy of BadRequest/Unavailable that camd_http's `except` does not catch
    (12-05: every 400/503 a dropped connection; the hub's stream, past a restarted camd's head, never recovered). The entry runs
    vision.camd's own main."""
    import runpy

    import vision.camd as C

    called = []
    monkeypatch.setattr(C, "main", lambda: called.append(True))
    runpy.run_module("vision.camd", run_name="__main__")
    assert called == [True]


def test_idle_detection_runs_on_a_half_size_frame(monkeypatch):
    """#550: at the idle rate (nobody recording or watching) the head's searches run on a half-size
    frame -- the full-size ArUco/ChArUco search at 1/s was the idle CPU (22% on felix with no
    subscriber) -- and the corners come back in full-frame pixels; busy (recording/watched) is full size."""
    shapes, found = [], []

    def fake_detect(target, img, det):
        shapes.append(img.shape)
        found.append(np.array([[10.0, 20.0]]))
        return np.array([7]), found[-1]

    monkeypatch.setattr(camd, "detect", fake_detect)
    d = object.__new__(camd.Camd)
    vars(d).update(target=None, det=None, sdet=None, primary="board", probe_due=1e18)
    img = np.zeros((960, 1280), np.uint8)
    (ids, px), _ = d.targets(img, 10.0)  # (busy: the frame as it is)
    assert shapes == [(960, 1280)] and px.tolist() == [[10.0, 20.0]]
    shapes.clear()
    (ids, px), _ = d.targets(img, 11.0, busy=False)  # (idle: half size in, full-size pixels out)
    assert shapes == [(480, 640)] and px.tolist() == [[20.0, 40.0]]


def test_each_frame_searches_the_target_in_view_and_probes_the_other_once_a_second(monkeypatch):
    """#1030: the board (on for calibration) and the stickers (always on) each place the plate; both on every frame cost +80 % of the head's
    budget, so the one in view is searched each frame and the other probed every PROBE_S, taking over when it shows SEEN corners and the primary
    does not."""
    seen = {"board": 0, "stickers": 0}
    calls = []

    def fake_detect(target, img, det):
        kind = "stickers" if target is camd.STICKERS else "board"
        calls.append(kind)
        return np.arange(seen[kind]), np.zeros((seen[kind], 2))

    monkeypatch.setattr(camd, "detect", fake_detect)
    d = object.__new__(camd.Camd)
    vars(d).update(
        target=None, det=None, sdet=None, primary="board", probe_due=0.0
    )  # (fake_detect reads none of the detectors)
    img = np.zeros((4, 4), np.uint8)
    seen["board"] = 120
    (b, _), (s, _) = d.targets(img, 10.0)  # (the first frame probes: both searched)
    assert calls == ["board", "stickers"] and len(b) == 120 and len(s) == 0
    calls.clear()
    for k in range(9):  # (within PROBE_S: the board alone)
        d.targets(img, 10.0 + 0.1 * (k + 1))
    assert calls == ["board"] * 9 and d.primary == "board"
    seen["board"], seen["stickers"] = 0, 20  # the board taken off
    calls.clear()
    d.targets(img, 10.95)
    assert calls == ["board"] and d.primary == "board"  # (no probe yet: the stickers are not looked for)
    calls.clear()
    (_, _), (s, _) = d.targets(img, 11.0 + camd.PROBE_S)
    assert calls == ["board", "stickers"] and len(s) == 20 and d.primary == "stickers"
    calls.clear()
    d.targets(img, 11.1 + camd.PROBE_S)
    assert calls == ["stickers"]
    seen["board"] = (
        120  # the board back on (the stickers stay in view around it): its probe takes over, its calibrations get every frame
    )
    calls.clear()
    d.targets(img, 12.1 + camd.PROBE_S)
    assert calls == ["board", "stickers"] and d.primary == "board"
    calls.clear()
    d.targets(img, 12.2 + camd.PROBE_S)
    assert calls == ["board"]
