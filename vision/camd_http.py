"""camd's HTTP face (vision/camd.py holds the daemon). GET /status /frame /snap /stream; POST /record /stop /profile.

Status codes: 200 ok; 400 the request is wrong (bad name, seconds, mode, profile, fps, w); 404 an unknown path; 405 the path
exists with the other method; 409 busy (a recording, a name taken, the stream limit); 503 the camera is down or has no frame yet.
"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Generator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

import cv2

from .camd import BadRequest, Busy, Camd, Unavailable

GET_PATHS = ("/status", "/frame", "/snap", "/stream")
POST_PATHS = ("/record", "/stop", "/profile")
STREAM_MAX = 2  # concurrent /stream clients (00-R10: the hub's proxy caps its own too)
STREAM_FPS, STREAM_W = 10.0, 640  # the defaults; the proxy asks for exactly these


def _num(q: dict, key: str, default: float) -> float:
    try:
        return float(q.get(key, default))
    except ValueError:
        raise BadRequest(f"{key}: a number") from None


def _jpeg(img, w: int) -> bytes:
    if w < img.shape[1]:
        img = cv2.resize(img, (w, round(img.shape[0] * w / img.shape[1])), interpolation=cv2.INTER_AREA)
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])[1].tobytes()


def make_handler(camd: Camd, streams: threading.Semaphore) -> type[BaseHTTPRequestHandler]:
    def stream(fps: float, w: int) -> Generator[bytes, None, None]:
        """multipart/x-mixed-replace frames of the newest image, at most `fps` a second: one tap for this client only."""
        tap = camd.tap()
        try:
            due = 0.0
            while (g := tap.read()) is not None:
                if time.monotonic() < due:
                    continue
                due = time.monotonic() + 1.0 / fps
                body = _jpeg(g.image, w)
                yield b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(body) + body + b"\r\n"
        finally:
            camd.untap(tap)
            streams.release()

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            u = urlparse(self.path)
            if u.path in POST_PATHS:
                return self._send(405, {"ok": False, "msg": f"{u.path} is POST"})
            if u.path not in GET_PATHS:
                return self._send(404, {"ok": False, "msg": "GET /status | /frame | /snap | /stream?fps=&w= ; POST /record /stop /profile"})
            try:
                if u.path == "/snap":
                    return self._send(200, camd.snap(), "image/jpeg")
                if u.path == "/stream":
                    return self._stream(parse_qs(u.query))
                if u.path == "/frame":
                    return self._send(200, camd.newest())
                return self._send(200, camd.health())
            except Unavailable as e:
                return self._send(503, {"ok": False, "msg": str(e)})
            except BadRequest as e:
                return self._send(400, {"ok": False, "msg": str(e)})

        def do_POST(self):
            u = urlparse(self.path)
            if u.path in GET_PATHS:
                return self._send(405, {"ok": False, "msg": f"{u.path} is GET"})
            if u.path not in POST_PATHS:
                return self._send(404, {"ok": False, "msg": "POST /record?name=&mode=plate|lens&seconds= | /stop | /profile?name="})
            q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
            try:
                if u.path == "/record":
                    res = camd.record(q.get("name", ""), q.get("mode", "plate"), _num(q, "seconds", 120.0))
                elif u.path == "/stop":
                    res = camd.stop()
                else:
                    res = camd.set_profile(q.get("name", ""))
                return self._send(200, res)
            except BadRequest as e:
                return self._send(400, {"ok": False, "msg": str(e)})
            except Busy as e:
                return self._send(409, {"ok": False, "msg": str(e)})
            except Unavailable as e:
                return self._send(503, {"ok": False, "msg": str(e)})

        def _stream(self, q: dict) -> None:
            fps, w = _num(q, "fps", STREAM_FPS), int(_num(q, "w", STREAM_W))
            if not 0 < fps <= 30 or not 160 <= w <= 1280:
                raise BadRequest("fps in (0, 30], w in [160, 1280]")
            if camd.dead:
                raise Unavailable(camd.dead)
            if not streams.acquire(blocking=False):
                return self._send(409, {"ok": False, "msg": f"{STREAM_MAX} stream clients already"})
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            gen = stream(fps, w)
            try:
                for chunk in gen:
                    self.wfile.write(chunk)
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                gen.close()

        def _send(self, code: int, body, ctype: str = "application/json") -> None:
            data = body if isinstance(body, bytes) else json.dumps(body, indent=1).encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype if isinstance(body, bytes) else "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, *a):
            pass

    return Handler


def serve(camd: Camd, bind: str, port: int) -> None:
    streams = threading.Semaphore(STREAM_MAX)
    ThreadingHTTPServer((bind, port), make_handler(camd, streams)).serve_forever()

