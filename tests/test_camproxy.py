"""host/camera/camproxy.py against a fake camd (no camera, no felix): camd down is a 503 {camera: down}; the stream's bytes pass through."""

import asyncio
import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer

from host.camera import camproxy


class FakeCamd(BaseHTTPRequestHandler):
    def do_GET(self):
        if self.path.startswith("/stream"):
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.end_headers()
            for i in range(3):
                self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\n\r\nFRAME%d\r\n" % i)
                self.wfile.flush()
            return
        body, ctype = (
            (json.dumps({"camera": "ok"}).encode(), "application/json")
            if self.path == "/status"
            else (b"JPEG", "image/jpeg")
        )
        self.send_response(200 if self.path in ("/status", "/snap") else 404)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


async def _with_client(check) -> None:
    app = web.Application()
    for (path, method), h in camproxy.handlers().items():
        app.router.add_route(method, path, h)
    async with TestClient(TestServer(app)) as client:
        await check(client)


def test_proxy_returns_503_when_camd_down(monkeypatch):
    monkeypatch.setattr(camproxy, "CAMD", "http://127.0.0.1:9")  # the discard port: nothing listens there

    async def check(client):
        r = await client.get("/api/camera/status")
        assert r.status == 503 and (await r.json())["camera"] == "down"
        assert (await client.get("/api/camera/snap")).status == 503

    asyncio.run(_with_client(check))


GO = threading.Event()  # set in a test's teardown: lets every fake camd that holds its stream open end it


class HoldCamd(BaseHTTPRequestHandler):
    """one frame, then nothing and no close until GO: a stalled camera behind a live camd (or a client that stays)."""

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.end_headers()
        self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: 6\r\n\r\nFRAME0\r\n")
        self.wfile.flush()
        GO.wait(30)

    def log_message(self, *a):
        pass


class RefusingCamd(BaseHTTPRequestHandler):
    """camd's own refusal: every client slot taken, or the camera dead."""

    def do_GET(self):
        body = b'{"ok": false}'
        self.send_response(503)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


class GarbageCamd(BaseHTTPRequestHandler):
    """something that is not camd answers on its port: bytes that are not an HTTP response."""

    def do_GET(self):
        self.wfile.write(b"garbage\r\n\r\n")

    def log_message(self, *a):
        pass


def _serve(monkeypatch, handler, up_timeout=None):
    GO.clear()
    srv = ThreadingHTTPServer(("127.0.0.1", 0), handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(camproxy, "CAMD", f"http://127.0.0.1:{srv.server_address[1]}")
    if up_timeout is not None:
        monkeypatch.setattr(camproxy, "UP_TIMEOUT", up_timeout)
    return srv


def _free() -> int:
    return camproxy.streams_free()


async def _all_free(budget=3.0) -> bool:
    end = time.monotonic() + budget
    while _free() != camproxy.STREAM_CLIENTS and time.monotonic() < end:
        await asyncio.sleep(0.05)
    return _free() == camproxy.STREAM_CLIENTS


def test_a_silent_camd_ends_the_stream_and_frees_the_slot(monkeypatch):
    srv = _serve(monkeypatch, HoldCamd, up_timeout=0.3)

    async def check(client):
        t0 = time.monotonic()
        r = await client.get("/api/camera/stream")
        assert b"FRAME0" in await r.read()  # the body ends cleanly after the silence, not with a broken connection
        assert time.monotonic() - t0 < 2.5, (
            "the stream waited for camd far beyond UP_TIMEOUT"
        )  # camd itself stays silent for 30 s
        assert await _all_free(), f"a slot was not freed ({_free()} of {camproxy.STREAM_CLIENTS})"

    try:
        asyncio.run(_with_client(check))
    finally:
        GO.set()
        srv.shutdown()


def test_a_refused_or_unreachable_camd_never_leaks_a_slot(monkeypatch):
    srv = _serve(monkeypatch, RefusingCamd)

    async def check(client):
        for _ in range(camproxy.STREAM_CLIENTS + 2):  # more asks than slots: a leak per ask would run dry
            r = await client.get("/api/camera/stream")
            assert r.status == 503
            assert _free() == camproxy.STREAM_CLIENTS
        monkeypatch.setattr(camproxy, "CAMD", "http://127.0.0.1:9")  # nothing listens: camd down
        for _ in range(camproxy.STREAM_CLIENTS + 2):
            r = await client.get("/api/camera/stream")
            assert r.status == 503 and (await r.json())["camera"] == "down"
            assert _free() == camproxy.STREAM_CLIENTS

    try:
        asyncio.run(_with_client(check))
    finally:
        srv.shutdown()


def test_a_port_that_is_not_camd_never_leaks_a_slot(monkeypatch):
    srv = _serve(monkeypatch, GarbageCamd)

    async def check(client):
        for _ in range(
            camproxy.STREAM_CLIENTS + 2
        ):  # a leak per ask would run the slots dry (every later ask a 503 "already")
            r = await client.get("/api/camera/stream")
            assert r.status == 503 and (await r.json())["camera"] == "down"
            assert _free() == camproxy.STREAM_CLIENTS

    try:
        asyncio.run(_with_client(check))
    finally:
        srv.shutdown()


def test_the_proxy_serves_two_clients_and_a_third_gets_503(monkeypatch):
    srv = _serve(monkeypatch, HoldCamd, up_timeout=5.0)

    async def check(client):
        held = [await client.get("/api/camera/stream") for _ in range(camproxy.STREAM_CLIENTS)]
        assert all(r.status == 200 for r in held) and _free() == 0
        third = await client.get("/api/camera/stream")
        assert third.status == 503 and (await third.json())["ok"] is False
        GO.set()  # camd ends both streams
        for r in held:
            await r.read()
        assert await _all_free(), "the slots did not come back"
        again = await client.get("/api/camera/stream")
        assert again.status == 200  # and a new client is served
        await again.read()

    try:
        asyncio.run(_with_client(check))
    finally:
        GO.set()
        srv.shutdown()


def test_proxy_streams_bytes_and_reports_status(monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), FakeCamd)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(camproxy, "CAMD", f"http://127.0.0.1:{srv.server_address[1]}")

    async def check(client):
        r = await client.get("/api/camera/stream")
        body = await r.read()
        assert b"FRAME0" in body and b"FRAME2" in body
        status = await client.get("/api/camera/status")
        assert status.status == 200 and (await status.json()) == {"camera": "ok"}

    try:
        asyncio.run(_with_client(check))
    finally:
        srv.shutdown()


class FloodCamd(BaseHTTPRequestHandler):
    """camd streaming without pause (frames as fast as the socket takes them) until GO."""

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.end_headers()
        frame = b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + b"J" * 65536 + b"\r\n"
        try:
            while not GO.is_set():
                self.wfile.write(frame)
        except OSError:
            pass

    def log_message(self, *a):
        pass


def test_a_page_that_stops_reading_frees_its_slot_within_the_write_timeout(monkeypatch):
    """#395: a page gone without a reset (asleep, off Wi-Fi) takes no bytes; the proxy's write waits on its full socket. Bounded by
    WRITE_TIMEOUT, the stream ends and the slot comes back (unbounded, TCP's retries would hold it for minutes)."""
    import socket

    srv = _serve(monkeypatch, FloodCamd, up_timeout=5.0)
    monkeypatch.setattr(camproxy, "WRITE_TIMEOUT", 0.5)

    async def check(client):
        s = socket.socket()
        s.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, 4096)  # a small window: the proxy's writes block soon
        s.connect((client.host, client.port))
        s.sendall(b"GET /api/camera/stream HTTP/1.1\r\nHost: x\r\n\r\n")  # and then never reads
        t0 = time.monotonic()
        end = t0 + 3.0
        while _free() == camproxy.STREAM_CLIENTS and time.monotonic() < end:  # the stream takes its slot
            await asyncio.sleep(0.02)
        assert _free() < camproxy.STREAM_CLIENTS, "the stream never started"
        assert await _all_free(budget=4.0), f"a stalled page kept its slot ({_free()} of {camproxy.STREAM_CLIENTS})"
        assert time.monotonic() - t0 < 4.0
        s.close()

    try:
        asyncio.run(_with_client(check))
    finally:
        GO.set()
        srv.shutdown()
