"""host/camera/camproxy.py against a fake camd (no camera, no felix): camd down is a 503 {camera: down}; the stream's bytes pass through."""

import asyncio
import json
import threading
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
        body, ctype = (json.dumps({"camera": "ok"}).encode(), "application/json") if self.path == "/status" else (b"JPEG", "image/jpeg")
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


class SilentCamd(BaseHTTPRequestHandler):
    """one frame, then nothing and no close: a stalled camera behind a live camd."""

    def do_GET(self):
        self.send_response(200)
        self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
        self.end_headers()
        self.wfile.write(b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: 6\r\n\r\nFRAME0\r\n")
        self.wfile.flush()
        threading.Event().wait(3)

    def log_message(self, *a):
        pass


def test_a_silent_camd_ends_the_stream_and_frees_the_slot(monkeypatch):
    srv = ThreadingHTTPServer(("127.0.0.1", 0), SilentCamd)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(camproxy, "CAMD", f"http://127.0.0.1:{srv.server_address[1]}")
    monkeypatch.setattr(camproxy, "UP_TIMEOUT", 0.3)

    async def check(client):
        r = await client.get("/api/camera/stream")
        assert b"FRAME0" in await r.read()  # the body ends cleanly after the silence, not with a broken connection
        assert camproxy._streams.acquire(blocking=False), "the slot was not freed"
        camproxy._streams.release()

    try:
        asyncio.run(_with_client(check))
    finally:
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
