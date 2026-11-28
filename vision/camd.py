"""camd: the board camera's daemon on felix. One process owns the camera; you talk to it over HTTP (the tailnet only), as
`legsd` owns the G474. Why a daemon: macOS gives the camera only to a process a person allowed (TCC), and an ssh session can
never be shown the "Allow" prompt. Start it once from Terminal.app on felix (Screen Sharing: vnc://100.118.39.104):

    cd ~/tmp/sp2/board-wt && uv run --frozen python -m vision.camd        (click Allow; leave the window open)

It runs at nice NICE, one OpenCV thread, and detects at most MAX_FPS frames a second while recording (1 a second otherwise; the
rest are grabbed and dropped): felix also runs legsd, which faults the G474 if it is stalled > 250 ms. A 1.5 s still is ~9 frames.

Then from anywhere on the tailnet (oscar):
    curl -s 100.118.39.104:8751/status                       camera mode, fps, corners in the newest frame
    curl -s 100.118.39.104:8751/snap -o snap.jpg             the newest frame with the corners drawn (look before trusting)
    curl -s 100.118.39.104:8751/frame                        the newest corners (ids, px, wall time): ident/skipwatch.py
    curl -s '100.118.39.104:8751/record?name=plate1&mode=plate&seconds=120'   start a recording (returns at once)
    curl -s 100.118.39.104:8751/stop                         end it early

A recording (~/tmp/sp2/board/<name>/): `rows.jsonl`, one line per detected frame: t (s, the daemon's clock at the grab),
the legs' theta and state read from legsd's status file at that moment (mode=plate; deg, legsd's own convention), the
ChArUco ids and their raw pixels (OpenCV convention). Raw images: every frame's PNG in mode=lens (the hand-held lens
calibration needs the images themselves, ident/boardcal.py lens), one every IMG_EVERY s in mode=plate (the corners are the
measurement; the images are for looking back). `info.json`: the camera's negotiated mode, the target, when.
"""

from __future__ import annotations

import argparse
import json
import os
import threading
import time
from dataclasses import asdict
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import cv2
import numpy as np

from .source import CameraError, UsbSource
from .target import Target, detect, detector

BIND, PORT = "100.118.39.104", 8751
OUT = Path(os.path.expanduser("~/tmp/sp2/board"))
LEGSD = Path(os.path.expanduser("~/tmp/sp2/ctl/status.txt"))
IMG_EVERY = 0.5  # s between saved images in mode=plate
LENS_MIN = 20  # corners a lens-mode frame needs to be kept
MAX_FPS = 6.0  # frames detected per second while recording (1 when not): a detection is 37 ms of an M4 core and ~2× that on
# felix under load, where legsd faults if it is stalled > 250 ms (2026-11-28: 10/s with OpenCV's threads held ~1 core)
NICE = 10  # below legsd and the host


def legs_status(path: Path = LEGSD) -> dict:
    """legsd's theta (6, deg) and state, read now ({} if legsd is not running)."""
    try:
        kv = dict(ln.split("=", 1) for ln in path.read_text().splitlines() if "=" in ln)
        return {"theta": [float(v) for v in kv["theta"].split()], "state": kv.get("state", "")}
    except (OSError, KeyError, ValueError):
        return {}


def open_camera(exposure_ms: float | None, fps: float = 30.0) -> UsbSource:
    """The first camera that gives 1280 × 960 MJPG (the DECXIN; felix's own FaceTime camera does not), asked for `fps`: every
    grabbed frame is decoded (120 fps cost 1.3 cores on felix, 2026-11-28) and the USB hub is shared with the G474."""
    errs = []
    for i in range(4):
        try:
            return UsbSource(i, fps=fps, exposure_ms=exposure_ms)
        except CameraError as e:
            errs.append(f"{i}: {e}")
    raise CameraError("no 1280x960 camera (is it plugged into felix, and was Allow clicked?): " + "; ".join(errs))


class Camd:
    def __init__(self, src: UsbSource, target: Target, max_fps: float = MAX_FPS):
        self.src, self.target, self.det, self.period = src, target, detector(target), 1.0 / max_fps
        self.lock, self.frame, self.t, self.n, self.t0 = threading.Lock(), None, 0.0, 0, time.monotonic()
        self.rec: dict | None = None
        self.last: tuple = (np.zeros(0, int), np.zeros((0, 2)), 0.0)  # ids, px, the grab on the wall clock
        self.watched = 0.0  # monotonic: /frame was asked for until then (frames are detected at max_fps, not 1/s)
        threading.Thread(target=self._grab, daemon=True, name="grab").start()
        threading.Thread(target=self._work, daemon=True, name="work").start()

    def _grab(self) -> None:
        while (g := self.src.read()) is not None:
            img = g.image if g.image.ndim == 2 else cv2.cvtColor(g.image, cv2.COLOR_BGR2GRAY)
            with self.lock:
                self.frame, self.t, self.n = img, g.t_recv, self.n + 1

    def _work(self) -> None:
        seen, due = -1, 0.0
        while True:
            with self.lock:
                img, t, n = self.frame, self.t, self.n
            if img is None or n == seen or time.monotonic() < due:
                time.sleep(0.01)
                continue
            busy = self.rec or time.monotonic() < self.watched
            seen, due = n, time.monotonic() + (self.period if busy else 1.0)
            legs = legs_status() if self.rec and self.rec["mode"] == "plate" else {}
            ids, px = detect(self.target, img, self.det)
            self.last = (ids, px, time.time() - (time.monotonic() - t))
            if self.rec:
                self._log(img, t, legs, ids, px)

    def _log(self, img, t: float, legs: dict, ids, px) -> None:
        r = self.rec
        assert r is not None
        if time.monotonic() > r["until"]:
            self.stop()
            return
        k = r["count"]
        save = (len(ids) >= LENS_MIN) if r["mode"] == "lens" else (t - r["last_img"] >= IMG_EVERY)
        name = f"{k:06d}.png" if save else None
        if save:
            cv2.imwrite(str(r["dir"] / name), img, [cv2.IMWRITE_PNG_COMPRESSION, 1])
            r["last_img"] = t
        wall = time.time() - (time.monotonic() - t)  # the grab on the wall clock: legsd's run files tick on it (5 ms, full precision)
        row = {"k": k, "t": round(t - self.t0, 4), "wall": round(wall, 4), **legs, "ids": ids.tolist(), "px": np.round(px, 3).tolist(), "img": name}
        r["fh"].write(json.dumps(row) + "\n")
        r["count"] = k + 1

    def record(self, name: str, mode: str, seconds: float) -> dict:
        if self.rec:
            return {"ok": False, "msg": f"recording {self.rec['name']}: stop it first"}
        if mode not in ("plate", "lens") or not name.replace("-", "").replace("_", "").isalnum():
            return {"ok": False, "msg": "name: letters, digits, - _; mode: plate | lens"}
        d = OUT / name
        if d.exists():
            return {"ok": False, "msg": f"{d} exists: choose another name (recordings are never overwritten)"}
        d.mkdir(parents=True)
        info = {"name": name, "mode": mode, "seconds": seconds, "started": time.strftime("%Y-%m-%d %H:%M:%S"),
                "camera": self.src.info, "target": asdict(self.target), "legsd": legs_status()}
        (d / "info.json").write_text(json.dumps(info, indent=1))
        self.rec = {"name": name, "mode": mode, "dir": d, "fh": open(d / "rows.jsonl", "w"), "count": 0, "last_img": -1e9,
                    "until": time.monotonic() + seconds}
        return {"ok": True, "msg": f"recording {d} for {seconds:g} s ({mode})"}

    def stop(self) -> dict:
        r, self.rec = self.rec, None
        if r is None:
            return {"ok": True, "msg": "not recording"}
        r["fh"].close()
        return {"ok": True, "msg": f"{r['dir']}: {r['count']} frames"}

    def status(self) -> dict:
        ids = self.last[0]
        return {"camera": self.src.info, "frames": self.n, "fps": round(self.n / max(time.monotonic() - self.t0, 1e-9), 1),
                "corners": len(ids), "of": len(self.target.corners()), "legs": legs_status(),
                "recording": None if not self.rec else {"name": self.rec["name"], "frames": self.rec["count"]}}

    def newest(self) -> dict:
        """The newest detection (ident/skipwatch.py): asking keeps detection at max_fps for 3 s."""
        self.watched = time.monotonic() + 3.0
        ids, px, wall = self.last
        return {"wall": round(wall, 4), "ids": ids.tolist(), "px": np.round(px, 3).tolist()}

    def snap(self) -> bytes:
        with self.lock:
            img = None if self.frame is None else self.frame.copy()
        if img is None:
            return b""
        ids, px = detect(self.target, img, self.det)
        out = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        for p in px:
            cv2.circle(out, (int(round(p[0])), int(round(p[1]))), 5, (0, 220, 0), 2)
        cv2.putText(out, f"{len(ids)} corners", (12, 36), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 220, 0), 2)
        return cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()


def serve(camd: Camd, bind: str, port: int) -> None:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            u = urlparse(self.path)
            q = {k: v[0] for k, v in parse_qs(u.query).items()}
            if u.path == "/snap":
                body, ctype = camd.snap(), "image/jpeg"
            else:
                if u.path == "/status":
                    res = camd.status()
                elif u.path == "/frame":
                    res = camd.newest()
                elif u.path == "/record":
                    res = camd.record(q.get("name", ""), q.get("mode", "plate"), float(q.get("seconds", 120)))
                elif u.path == "/stop":
                    res = camd.stop()
                else:
                    res = {"ok": False, "msg": "GET /status | /frame | /snap | /record?name=&mode=plate|lens&seconds= | /stop"}
                body, ctype = json.dumps(res, indent=1).encode(), "application/json"
            self.send_response(200)
            self.send_header("Content-Type", ctype)
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *a):
            pass

    ThreadingHTTPServer((bind, port), Handler).serve_forever()


def main() -> None:
    ap = argparse.ArgumentParser(description="The board camera's daemon (vision/camd.py).")
    ap.add_argument("--bind", default=BIND)
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--exposure-ms", type=float, default=None, help="manual exposure (still frames tolerate auto)")
    ap.add_argument("--square", type=float, default=Target.square, help="the print's measured square, mm")
    ap.add_argument("--max-fps", type=float, default=MAX_FPS, help="frames detected per second (the rest are dropped)")
    ap.add_argument("--cam-fps", type=float, default=30.0, help="the camera's own rate (each frame is decoded)")
    a = ap.parse_args()
    os.nice(NICE)
    cv2.setNumThreads(1)  # no bursts across felix's cores next to legsd
    camd = Camd(open_camera(a.exposure_ms, a.cam_fps), Target(square=a.square, marker=0.75 * a.square), a.max_fps)
    print(f"camd: {camd.src.info['size']} {camd.src.info['fourcc']} {camd.src.info['fps']:g} fps; http://{a.bind}:{a.port}/status", flush=True)
    serve(camd, a.bind, a.port)


if __name__ == "__main__":
    main()
