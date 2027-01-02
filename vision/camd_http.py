"""camd's HTTP face (vision/camd.py holds the daemon). GET /status /frame /snap /stream; POST /record /stop /profile.

Status codes: 200 ok; 400 the request is wrong (bad name, seconds, mode, profile, fps, w); 403 the caller is not let in (its
address, Host or Origin: hwc.serve.access, the hubs' rule and their allow-list, deploy/ops.json `allow`); 404 an unknown path; 405 the path exists with the other
method; 409 busy (a recording, a name taken, the stream limit); 503 the camera is down or has no frame yet.
"""

from __future__ import annotations

import json
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from urllib.parse import parse_qs, urlparse

import cv2
from hwc.ops import endpoints
from hwc.ops.config import load_ops
from hwc.serve.access import LOCAL, Allow

from .camd import BadRequest, Busy, Camd, Unavailable
from .camd_modes import RECORD_MODES

OPS = Path(__file__).resolve().parent.parent / "deploy" / "ops.json"  # its `allow`: who besides this machine may ask
GET_PATHS = ("/status", "/detections", "/snap", "/stream")
WAIT_DEFAULT = 0.0  # s: a /detections call without wait= answers at once
POST_PATHS = ("/record", "/stop", "/profile")
STREAM_MAX = 3  # concurrent /stream clients (§6.5): a fourth gets 503
STREAM_FPS = 5.0  # the most a stream client gets a second (§6.5); a request above it is capped
STREAM_W, STREAM_H, STREAM_Q = 640, 480, 70  # the frame size and JPEG quality (§6.5)
KEEPALIVE_IDLE_S = (
    30.0  # s: an idle keep-alive connection is closed, and its thread with it (#491: the hub polls on one connection)
)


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


class _Base(BaseHTTPRequestHandler):
    """Every request passes the access rule in parse_request, before any do_GET/do_POST (a 403 names the refusal). Connections are kept
    alive (HTTP/1.1): every answer carries its Content-Length (_send), and a stream or a refusal ends its connection."""

    protocol_version = "HTTP/1.1"
    timeout = KEEPALIVE_IDLE_S
    allow = Allow.parse(None)  # this machine only (serve() sets the deployed one's)

    def parse_request(self) -> bool:
        if not super().parse_request():
            return False
        asked = SimpleNamespace(
            host=self.headers.get("Host", ""),
            headers=self.headers,
            remote=self.client_address[0],
            path=self.path.partition("?")[0],
        )  # what Allow.why reads of a request
        if why := self.allow.why(cast(Any, asked)):
            self.close_connection = (
                True  # (a refused request's body, if any, is not read: the connection does not go on)
            )
            self._send(403, {"ok": False, "msg": why})
            return False
        body = self.headers.get("Content-Length", "")
        if body.isdigit() and int(
            body
        ):  # no handler reads a request's body: read it, or the next request on this connection is wrong
            self.rfile.read(int(body))
        return True

    def _send(self, code: int, body, ctype: str = "application/json") -> None:
        data = body if isinstance(body, bytes) else json.dumps(body, indent=1).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype if isinstance(body, bytes) else "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


def _frames(handler: BaseHTTPRequestHandler, camd: Camd, fps: float) -> None:
    """multipart/x-mixed-replace frames of the newest image to the handler's wfile, at most `fps` a second, until the camera ends or
    the client goes (the write raises): one tap for this client only, untapped however it ends. A stream has no length: it ends its
    connection (HTTP/1.1 keep-alive is for the answers that have one)."""
    handler.close_connection = True
    tap = camd.tap()
    try:
        due = 0.0
        while (g := tap.read()) is not None:
            if (
                time.monotonic() < due or g.image is None
            ):  # (not decoded: it came before this client's tap; the next one is)
                continue
            due = time.monotonic() + 1.0 / fps
            body = _jpeg(g.image)
            handler.wfile.write(
                b"--frame\r\nContent-Type: image/jpeg\r\nContent-Length: %d\r\n\r\n" % len(body) + body + b"\r\n"
            )
    finally:
        camd.untap(tap)


def make_handler(camd: Camd, streams: threading.Semaphore) -> type[_Base]:
    class Handler(_Base):
        def do_GET(self):
            u = urlparse(self.path)
            if u.path in POST_PATHS:
                return self._send(405, {"ok": False, "msg": f"{u.path} is POST"})
            if u.path not in GET_PATHS:
                return self._send(
                    404,
                    {
                        "ok": False,
                        "msg": "GET /status | /detections?since=&wait=&watch= | /snap | /stream?fps=&w= ; POST /record /stop /profile",
                    },
                )
            q = {
                k: v[0] for k, v in parse_qs(u.query).items()
            }  # (one value a key: parse_qs gives lists, and a list is no number)
            try:
                if u.path == "/snap":
                    return self._send(200, camd.snap(), "image/jpeg")
                if u.path == "/stream":
                    return self._stream(q)
                if u.path == "/detections":
                    since = None if "since" not in q else _int(q, "since")
                    return self._send(200, camd.detections(since, _num(q, "wait", WAIT_DEFAULT), q.get("watch") != "0"))
                return self._send(
                    503 if camd.dead else 200, camd.health()
                )  # dead: 503 with camera "dead" and the error
            except Unavailable as e:
                return self._send(503, {"ok": False, "msg": str(e)})
            except BadRequest as e:
                return self._send(400, {"ok": False, "msg": str(e)})

        def do_POST(self):
            u = urlparse(self.path)
            if u.path in GET_PATHS:
                return self._send(405, {"ok": False, "msg": f"{u.path} is GET"})
            if u.path not in POST_PATHS:
                return self._send(
                    404,
                    {
                        "ok": False,
                        "msg": f"POST /record?name=&mode={'|'.join(RECORD_MODES)}&seconds= | /stop | /profile?name=",
                    },
                )
            q = {k: v[0] for k, v in parse_qs(urlparse(self.path).query).items()}
            try:
                if u.path == "/record":
                    res = camd.record(q.get("name", ""), q.get("mode", "plate"), _num(q, "seconds", 120.0))
                elif u.path == "/stop":
                    res = camd.stop(q.get("mode"))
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
            try:  # the slot is this request's until here ends, however it ends (a client gone before the first frame too)
                self.send_response(200)
                self.send_header("Content-Type", "multipart/x-mixed-replace; boundary=frame")
                self.send_header("Cache-Control", "no-store")
                self.end_headers()
                _frames(self, camd, min(fps, STREAM_FPS))
            except (BrokenPipeError, ConnectionResetError):
                pass
            finally:
                streams.release()

        def log_message(self, *a):
            pass

    return Handler


def serve(camd: Camd, bind: str, port: int) -> None:
    streams = threading.Semaphore(STREAM_MAX)
    handler = make_handler(camd, streams)
    handler.allow = Allow.parse(
        endpoints.allow(load_ops(OPS)), None if bind in LOCAL else bind, "deploy/ops.json `allow`"
    )
    ThreadingHTTPServer((bind, port), handler).serve_forever()
