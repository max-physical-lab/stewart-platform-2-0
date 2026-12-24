"""Probe: one recording off the tap and the next on under one lock (realhold.make_way): does camd get the first one's stop before the second one's record?
A camd over HTTP with vision/camd.py's own rule (a video running: refused)."""

from __future__ import annotations

import json
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from host.camera import camproxy
from host.served import recvideo


class Camd:
    def __init__(self):
        self.now, self.log, self.lock = None, [], threading.Lock()

    def record(self, name):
        with self.lock:
            self.log.append(f"record {name}")
            if self.now is not None:
                return {"ok": False, "msg": f"a video is being recorded ({self.now})"}
            self.now = name
            return {"ok": True, "msg": ""}

    def stop(self):
        with self.lock:
            self.log.append("stop")
            was, self.now = self.now, None
            return {"ok": True, "msg": str(was)}


@pytest.fixture
def camd(monkeypatch):
    c = Camd()

    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            u = urllib.parse.urlparse(self.path)
            q = dict(urllib.parse.parse_qsl(u.query))
            got = c.record(q["name"]) if u.path == "/record" else c.stop()
            body = json.dumps(got).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    monkeypatch.setattr(camproxy, "CAMD", f"http://127.0.0.1:{srv.server_address[1]}")
    yield c
    srv.shutdown()


def test_the_second_trials_video_starts(camd):
    n, lost, orders = 300, 0, {}
    for i in range(n):
        camd.log.clear()
        camd.now = None
        one = recvideo.Video(f"one{i}", 40.0)
        while camd.now is None:
            time.sleep(0.001)
        one.stop()
        two = recvideo.Video(f"two{i}", 40.0)
        end = time.monotonic() + 5
        while len(camd.log) < 3 and time.monotonic() < end:
            time.sleep(0.001)
        time.sleep(0.002)
        lost += camd.now != f"two{i}"
        k = " > ".join(x.rstrip("0123456789") for x in camd.log)
        orders[k] = orders.get(k, 0) + 1
        two.stop()
        for v in (one, two):
            v.thread.join(5)
    print(f"\n== {n} hand-overs: the second trial has no video in {lost}; orders {orders}")
