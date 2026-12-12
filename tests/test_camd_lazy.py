"""#491: camd decodes a frame only when a consumer wants it (the head's due detection, a snap, a stream tap); the HTTP face keeps a
connection for many requests; the hub's client reuses its connection and redoes one that camd closed while idle. No camera: a
generated MJPG file, a fake camera, and local servers."""

from __future__ import annotations

import http.client
import socket
import threading
import time
from collections.abc import Callable
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import cv2
import pytest
import numpy as np

from host.camera import camproxy
from vision import camd, camd_http
from vision.source import Grab, Source, VideoSource
from vision.target import Target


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


def test_idle_the_head_detects_a_second_and_decodes_only_the_frames_that_are_due():
    src = CountingSrc()
    c = camd.Camd(lambda p: src, Target())
    try:
        time.sleep(2.5)
    finally:
        src.close()
    assert src.read_n >= 20
    assert c.seq >= 2  # the head still detects: one a second while idle (the first at once)
    assert src.decoded <= 0.2 * src.read_n + 3  # the frames of its due times, not all of them (#491)


@pytest.mark.timing  # a latency claim: a snap while idle decodes a frame in about a frame time (a speed)
def test_a_snap_while_idle_gets_a_frame_decoded_for_it():
    src = CountingSrc()
    c = camd.Camd(lambda p: src, Target())
    try:
        time.sleep(0.2)  # the head detected at once; its next detection is about a second on, and nothing decodes in between
        t0, seq0 = time.monotonic(), c.frame_seq
        jpg = c.snap()
        dt = time.monotonic() - t0
    finally:
        src.close()
    assert jpg[:2] == b"\xff\xd8"
    assert dt < 0.5 and c.frame_seq > seq0  # a frame decoded for it: about one frame time, not the head's next due (#491)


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
    held = camproxy._conn.held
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
        assert camproxy._get("/status")[0] == 200
        first = _held_sock()
        assert camproxy._get("/status")[0] == 200
        assert _held_sock() is first  # one connection for both calls
        assert camproxy._get("/drop-after")[0] == 200
        assert camproxy._get("/status") == (200, b'{"camera": "ok"}', "application/json")  # the dropped one is redone, once
        assert _held_sock() is not first
    finally:
        camproxy._drop()
        srv.shutdown()
        srv.server_close()
