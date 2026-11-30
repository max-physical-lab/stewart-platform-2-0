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

GET_PATHS = ("/status", "/detections", "/snap", "/stream")
WAIT_DEFAULT = 0.0  # s: a /detections call without wait= answers at once
POST_PATHS = ("/record", "/stop", "/profile")
STREAM_MAX = 3  # concurrent /stream clients (§6.5): a fourth gets 503
STREAM_FPS = 5.0  # the most a stream client gets a second (§6.5); a request above it is capped
STREAM_W, STREAM_H, STREAM_Q = 640, 480, 70  # the frame size and JPEG quality (§6.5)


def _num(q: dict, key: str, default: float) -> float:
    try:
        return float(q.get(key, default))
    except ValueError:
        raise BadRequest(f"{key}: a number") from None


def _int(q: dict, key: str) -> int:
    try:
        return int(q[key])
    except ValueError:
        raise BadRequest(f"{key}: an integer") from None


def _jpeg(img) -> bytes:
    img = cv2.resize(img, (STREAM_W, STREAM_H), interpolation=cv2.INTER_AREA)
    return cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, STREAM_Q])[1].tobytes()


def make_handler(camd: Camd, streams: threading.Semaphore) -> type[BaseHTTPRequestHandler]:
    def stream(fps: float) -> Generator[bytes, None, None]:
        """multipart/x-mixed-replace frames of the newest image, at most `fps` a second: one tap for this client only."""
        tap = camd.tap()
        try:
            due = 0.0
            while (g := tap.read()) is not None:
                if time.monotonic() < due:
                    continue
                due = time.monotonic() + 1.0 / fps
                body = _jpeg(g.image)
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
                return self._send(404, {"ok": False, "msg": "GET /status | /detections?since=&wait= | /snap | /stream?fps=&w= ; POST /record /stop /profile"})
            try:
                if u.path == "/snap":
                    return self._send(200, camd.snap(), "image/jpeg")
                if u.path == "/stream":
                    return self._stream(parse_qs(u.query))
                if u.path == "/detections":
                    q = {k: v[0] for k, v in parse_qs(u.query).items()}
                    since = None if "since" not in q else _int(q, "since")
                    return self._send(200, camd.detections(since, _num(q, "wait", WAIT_DEFAULT)))
                return self._send(503 if camd.dead else 200, camd.health())  # dead: 503 with camera "dead" and the error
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
                return self._send(201 if u.path == "/record" else 200, res)
            except BadRequest as e:
                return self._send(400, {"ok": False, "msg": str(e)})
            except Busy as e:
                return self._send(409, {"ok": False, "msg": str(e)})
            except Unavailable as e:
                return self._send(503, {"ok": False, "msg": str(e)})

        def _stream(self, q: dict) -> None:
            fps = _num(q, "fps", STREAM_FPS)
            if not 0 < fps <= 30:
                raise BadRequest("fps: a number in (0, 30]")
            if camd.dead:
                raise Unavailable(camd.dead)
            if not streams.acquire(blocking=False):
                return self._send(503, {"ok": False, "msg": f"{STREAM_MAX} stream clients already"})
            self.send_response(200)
            self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            gen = stream(min(fps, STREAM_FPS))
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

