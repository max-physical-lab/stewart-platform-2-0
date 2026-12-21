"""#491: camd decodes a frame only when a consumer wants it (the head's due detection, a snap, a stream tap); the HTTP face keeps a
connection for many requests; the hub's client reuses its connection and redoes one that camd closed while idle. No camera: a
generated MJPG file, a fake camera, and local servers."""

from __future__ import annotations

import http.client
import math
import socket
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from types import SimpleNamespace
from typing import Any, cast

import cv2
import pytest
import numpy as np

from host.machine.absent import AbsentMachine
from host.session.basicmodes import Hold
from host.camera import camproxy, visioncal, visionstream
from tests.waiting import holds_within
from vision import camd_http
from vision import camd_core as camd
from vision.source import Grab, Source, VideoSource
from vision.target import Target
from tests.livestub import live_stub


def _avi(path, frames: int = 12, size: tuple[int, int] = (320, 240)):
    rng = np.random.default_rng(491)
    w = cv2.VideoWriter(str(path), cv2.VideoWriter.fourcc(*"MJPG"), 30.0, size, True)
    for _ in range(frames):
        w.write(rng.integers(0, 255, (size[1], size[0], 3), dtype=np.uint8))
    w.release()
    return path


class CountingSrc(Source):
    """A 30 fps camera: each read decodes (here: a blank image) only when `want` says so, and counts both."""

    info = {"source": "fake:491"}

    def __init__(self):
        self.read_n, self.decoded = 0, 0
        self.stop = threading.Event()

    def read(self, want: Callable[[], bool] = lambda: True):
        if self.stop.wait(1 / 30):
            return None
        wanted = want()
        self.read_n += 1
        self.decoded += wanted
        return Grab(np.zeros((960, 1280), np.uint8) if wanted else None, time.monotonic(), None, self.read_n - 1)

    def close(self):
        self.stop.set()


def test_a_video_frame_nobody_wants_is_not_decoded_and_a_wanted_one_is_bit_equal_to_the_plain_read(tmp_path):
    path = str(_avi(tmp_path / "a.avi"))
    skipped, plain = VideoSource(path, pace="virtual"), VideoSource(path, pace="virtual")
    g0 = skipped.read(lambda: False)
    assert g0 is not None and g0.image is None and g0.index == 0
    plain.read()  # frame 0 of the plain source, so the two line up from frame 1
    for k in range(1, 4):
        a, b = skipped.read(lambda: True), plain.read()
        assert a is not None and b is not None and a.image is not None and b.image is not None
        assert a.index == b.index == k and np.array_equal(a.image, b.image)


IDLE_WINDOW_S = 2.5


def _idle_run():
    """A 30 fps camera watched by nobody for the measured window: (the source, camd, the window in seconds).

    The window is the monotonic time the sleep actually took: a loaded node oversleeps IDLE_WINDOW_S, and the camd thread's reads
    and detections in that longer span are the rate the product declares, not a violation of the nominal window."""
    src = CountingSrc()
    c = camd.Camd(lambda p: src, Target())
    try:
        t0 = time.monotonic()
        time.sleep(IDLE_WINDOW_S)
        window = time.monotonic() - t0
    finally:
        src.close()
    return src, c, window


def _assert_idle_rate(src, c, window, grab_idle_s=camd.GRAB_IDLE_S):
    """What camd's declared idle rates allow in the window: the grab thread reads once per GRAB_IDLE_S (not the camera's 30/s) and the head detects
    once per IDLE_S, the first at once (the constants are the product's own: #550 moved them off the one-a-second #491 first set)."""
    reads_at_most = (
        math.ceil(window / grab_idle_s) + 2
    )  # (the first read at once, the last at the window's edge, a thread's start)
    assert 2 <= src.read_n <= reads_at_most, (
        f"{src.read_n} reads in {window:.2f} s while idle: the full rate is 30 a second (allowed {reads_at_most})"
    )
    assert 1 <= c.seq <= 1 + math.ceil(window / camd.IDLE_S), (
        f"{c.seq} detections in {window:.2f} s: one per {camd.IDLE_S} s, the first at once"
    )
    assert src.decoded <= 0.2 * src.read_n + 3  # the frames of its due times, not all of them (#491)


def test_idle_the_head_detects_at_the_idle_rate_and_decodes_only_the_frames_that_are_due():
    src, c, window = _idle_run()
    _assert_idle_rate(src, c, window)


def test_a_camd_that_reads_at_the_cameras_full_rate_while_idle_is_caught(monkeypatch):
    """The red case of the idle assertion: the grab thread's idle wait gone (it drains the camera at its rate again, the 13.3/s of #491) fails it."""
    monkeypatch.setattr(camd, "GRAB_IDLE_S", 0.0)
    with pytest.raises(AssertionError, match="while idle"):
        src, c, window = _idle_run()
        _assert_idle_rate(src, c, window)


@pytest.mark.timing  # a latency claim: a snap while idle decodes a frame in about a frame time (a speed)
def test_a_snap_while_idle_gets_a_frame_decoded_for_it():
    src = CountingSrc()
    c = camd.Camd(lambda p: src, Target())
    try:
        time.sleep(
            0.2
        )  # the head detected at once; its next detection is about a second on, and nothing decodes in between
        t0, seq0 = time.monotonic(), c.frame_seq
        jpg = c.snap()
        dt = time.monotonic() - t0
    finally:
        src.close()
    assert jpg[:2] == b"\xff\xd8"
    assert (
        dt < 0.5 and c.frame_seq > seq0
    )  # a frame decoded for it: about one frame time, not the head's next due (#491)


def test_a_stream_tap_gets_every_frame_decoded():
    src = CountingSrc()
    c = camd.Camd(lambda p: src, Target())
    tap = c.tap()
    try:
        frames = [tap.read() for _ in range(5)]
    finally:
        c.untap(tap)
        src.close()
    assert all(g is not None and g.image is not None for g in frames)


def test_the_http_face_keeps_one_connection_for_many_requests():
    src = CountingSrc()
    c = camd.Camd(lambda p: src, Target())
    srv = ThreadingHTTPServer(("127.0.0.1", 0), camd_http.make_handler(c, threading.Semaphore(3)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
    try:
        socks = []
        for path in ("/status", "/detections", "/status"):
            conn.request("GET", path)
            r = conn.getresponse()
            r.read()
            assert r.status == 200
            socks.append(conn.sock)
        assert socks[0] is not None and socks[0] is socks[1] is socks[2]
    finally:
        conn.close()
        srv.shutdown()
        srv.server_close()
        src.close()


def _held_sock():
    """The socket of this thread's kept connection to camd (the client keeps one a thread)."""
    held = camproxy.thread_conn.held
    assert held is not None
    return held[1].sock


class _KeepAlive(BaseHTTPRequestHandler):
    """HTTP/1.1 like camd; /drop-after answers, then closes the socket as an idle-timeout would."""

    protocol_version = "HTTP/1.1"

    def do_GET(self):
        body = b'{"camera": "ok"}'
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)
        if self.path == "/drop-after":
            self.close_connection = True
            self.connection.shutdown(socket.SHUT_RDWR)

    def log_message(self, *a):
        pass


def test_the_hub_client_reuses_one_connection_and_redoes_one_camd_closed_while_idle(monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), _KeepAlive)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(camproxy, "CAMD", f"http://127.0.0.1:{srv.server_address[1]}")
    try:
        assert camproxy.fetch("/status")[0] == 200
        first = _held_sock()
        assert camproxy.fetch("/status")[0] == 200
        assert _held_sock() is first  # one connection for both calls
        assert camproxy.fetch("/drop-after")[0] == 200
        assert camproxy.fetch("/status") == (
            200,
            b'{"camera": "ok"}',
            "application/json",
        )  # the dropped one is redone, once
        assert _held_sock() is not first
    finally:
        camproxy.drop_conn()
        srv.shutdown()
        srv.server_close()


def test_a_consumer_that_does_not_watch_leaves_detection_at_the_idle_rate():
    src = CountingSrc()
    c = camd.Camd(lambda p: src, Target())
    srv = ThreadingHTTPServer(("127.0.0.1", 0), camd_http.make_handler(c, threading.Semaphore(3)))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    conn = http.client.HTTPConnection("127.0.0.1", srv.server_address[1], timeout=5)
    try:
        for path in ("/detections?watch=0", "/detections?since=0&wait=0.1&watch=0"):
            conn.request("GET", path)
            r = conn.getresponse()
            r.read()
            assert r.status == 200
        assert c.watched == 0.0 and not c.wake.is_set()  # nothing asked for the full rate
        conn.request("GET", "/detections")
        conn.getresponse().read()
        assert c.watched > time.monotonic()
    finally:
        conn.close()
        srv.shutdown()
        srv.server_close()
        src.close()


def test_the_stream_asks_for_the_full_rate_only_while_its_owner_needs_it():
    asked: list[tuple] = []
    need = [False]
    seen = threading.Event()

    def fetch(since, wait, watch=True):
        asked.append((since, wait, watch))
        if since is not None and watch:
            seen.set()
        time.sleep(0.01)
        return {"head": 0, "gap": 0, "dets": []}

    reads = SimpleNamespace(start=lambda: None, stop=lambda: None)
    s = visionstream.VisionStream(
        reads=cast(Any, reads),
        store_path="",
        on_row=lambda r: None,
        worker=cast(Any, None),
        fetch=fetch,
        full=lambda: need[0],
    )
    s.start()
    try:
        assert holds_within(lambda: len(asked) > 2, 2.0)
        assert all(a[1:] == (visionstream.IDLE_WAIT, False) for a in asked[1:])
        need[0] = True
        assert seen.wait(2.0) and asked[-1][1:] == (visionstream.POLL_WAIT, True)
    finally:
        assert s.stop()


def _cal(tmp_path, emulated=False, state="off", drives=("off",) * 6, waiting=None, lost=None, absent=False):
    machine = AbsentMachine("no board") if absent else SimpleNamespace(zeros_injected=None, zeros_unverified=None)
    session = SimpleNamespace(
        machine=machine,
        waiting=waiting,
        host=SimpleNamespace(lost=lost, mode=Hold()),
        status=lambda: SimpleNamespace(state=state, drives=drives),
    )
    live = live_stub(session=session)
    return visioncal.VisionCal(
        live, {}, store_path=str(tmp_path / "c.json"), log_dir=tmp_path, worker=SimpleNamespace(), emulated=emulated
    )


def test_the_full_rate_is_asked_for_by_live_a_tap_power_or_a_pose_that_is_wanted(tmp_path):
    assert not _cal(tmp_path).full_rate()  # the bench at rest: released, pose known
    assert _cal(tmp_path, state="on", drives=("on",) * 6).full_rate()
    assert _cal(tmp_path, state="stopped", drives=("on",) * 6).full_rate()
    assert _cal(tmp_path, waiting=object()).full_rate()
    assert _cal(tmp_path, lost="no pose").full_rate()
    assert not _cal(tmp_path, absent=True, state="fault", lost="no encoder reads").full_rate()
    live = _cal(tmp_path)
    live.on = True
    assert live.full_rate()
    tapped = _cal(tmp_path)
    tapped.stream = cast(Any, SimpleNamespace(tap=lambda d: None))
    assert tapped.full_rate()


def test_an_emulated_machine_takes_the_cameras_full_rate_for_live_only_and_no_slip_verdict(tmp_path, monkeypatch):
    vc = _cal(tmp_path, emulated=True, state="on", drives=("on",) * 6)
    assert not vc.full_rate()
    vc.on = True
    assert vc.full_rate()
    monkeypatch.setattr(vc.slip, "consume", lambda row: True)
    assert not vc.guard({"ok": True})
    vc.start()
    try:
        assert vc.stream is None  # no camera of its own: nothing polls camd until Live
    finally:
        assert vc.stop()
