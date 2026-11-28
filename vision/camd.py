"""camd: the board camera's daemon on felix. One process owns the camera; HTTP is vision/camd_http.py (felix's loopback,
deploy/endpoints.json). Why a daemon: macOS gives the camera only to a process a person allowed (TCC); start it once from
Terminal.app on felix (Screen Sharing), click Allow, and leave the window open: `uv run --frozen python -m vision.camd`.

Supervised: a camera that fails or ends marks camd dead (`/status` camera "dead") and the process exits EXIT_DEAD for launchd's
KeepAlive to restart. One board head (its own TapSource) detects at MAX_FPS while recording or watched, 1 a second otherwise;
each grabbed frame goes to every tap, so a slow consumer only drops its own frames. A detector exception is counted; the head
carries on.

A recording (<board_dir>/<name>/): rows.jsonl (k, mono, t, wall, ids, px, img per detected frame; ident/boardcal.py retime adds
the legs' angles from the host's run ticks), info.json. Images: every frame in mode=lens, one every IMG_EVERY s in mode=plate.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import threading
import time
from collections.abc import Callable
from dataclasses import asdict

import cv2
import numpy as np

from host import paths

from .source import CameraError, Grab, Source, UsbSource
from .tap import TapSource
from .target import Target, detect, detector

BIND, PORT = paths.bind_addr("camd"), paths.port("camd")  # deploy/endpoints.json (loopback: pages reach it through the hub)
OUT = paths.board_dir()
IMG_EVERY = 0.5  # s between saved images in mode=plate
LENS_MIN = 20  # corners a lens-mode frame needs to be kept
MAX_FPS = 6.0  # frames detected per second while recording or watched (1 otherwise): a detection is 37 ms of an M4 core and
# ~2× that on felix under load, where the host faults if it is stalled > 250 ms (2026-11-28: 10/s with OpenCV's threads held ~1 core)
NICE = 10  # below the host
PROFILES = {"board": dict(fps=30.0), "ball": dict(fps=120.0)}  # the camera's rate per profile (main: --cam-fps, --ball-fps)
EXIT_DEAD = 3  # the process exit when the camera died: launchd restarts it (KeepAlive)
DEATH_NONES = 5  # consecutive empty reads before the stream counts as ended
REC_MAX_S = 600.0
NAME = re.compile(r"^[a-z0-9_-]{1,40}$")


class BadRequest(ValueError):
    """The request is wrong (400)."""


class Busy(RuntimeError):
    """The daemon is doing something else (409): a recording, a name taken."""


class Unavailable(RuntimeError):
    """The camera is down, or has no frame yet (503)."""


def gray(img: np.ndarray) -> np.ndarray:
    return img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)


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
    def __init__(self, open_src: Callable[[str], Source], target: Target, max_fps: float = MAX_FPS, profile: str = "board"):
        self.open_src, self.target, self.period, self.profile = open_src, target, 1.0 / max_fps, profile
        self.det = detector(target)  # the board head's detector: used by _work only
        self.snap_det, self.snap_lock = detector(target), threading.Lock()  # snap() has its own: never shared with the head
        self.lock = threading.Lock()  # guards everything below that is written by more than one thread
        self.src = open_src(profile)
        self.frame, self.t, self.n, self.t0 = None, 0.0, 0, time.monotonic()
        self.rec: dict | None = None
        self.last: tuple = (np.zeros(0, int), np.zeros((0, 2)), 0.0)  # ids, px, the grab on the wall clock
        self.watched = 0.0  # monotonic: /frame was asked for until then (frames are detected at max_fps, not 1/s)
        self.dead: str | None = None
        self.exit = 0  # the process exit code once the camera died (EXIT_DEAD), else 0
        self.errors, self.error_last = 0, None  # detector exceptions (the head carries on)
        self.gen = 0  # the camera generation: a closed source's thread must not kill the new one
        self.taps: list[TapSource] = []
        self.board_tap = self.tap()
        self._start_grab()
        threading.Thread(target=self._work, args=(self.board_tap,), daemon=True, name="work").start()

    def tap(self) -> TapSource:
        t = TapSource(self.src.info)
        with self.lock:
            self.taps.append(t)
        return t

    def untap(self, t: TapSource) -> None:
        t.close()
        with self.lock:
            if t in self.taps:
                self.taps.remove(t)

    def _start_grab(self) -> None:
        threading.Thread(target=self._grab, args=(self.src, self.gen), daemon=True, name="grab").start()

    def _grab(self, src: UsbSource, gen: int) -> None:
        nones = 0
        try:
            while True:
                g = src.read()
                if g is None:
                    nones += 1
                    if nones >= DEATH_NONES:
                        return self._die(gen, "camera stream ended")
                    continue
                nones = 0
                img = gray(g.image)
                with self.lock:
                    if gen != self.gen:
                        return
                    self.frame, self.t, self.n = img, g.t_recv, self.n + 1
                    taps = list(self.taps)
                for t in taps:
                    t.put(Grab(img, g.t_recv, g.t_capture, g.index))
        except Exception as e:  # CameraError and anything else: the camera is gone
            self._die(gen, repr(e))

    def _die(self, gen: int, why: str) -> None:
        with self.lock:
            if gen != self.gen or self.dead:
                return
            self.dead, self.exit = why, EXIT_DEAD
            taps, self.taps = self.taps, []
        for t in taps:
            t.close()

    def _work(self, tap: TapSource) -> None:
        due = 0.0
        while (g := tap.read()) is not None:
            now = time.monotonic()
            if now < due:
                continue
            with self.lock:
                busy = self.rec is not None or now < self.watched
            due = now + (self.period if busy else 1.0)
            try:
                img = gray(g.image)
                ids, px = detect(self.target, img, self.det)
                with self.lock:
                    self.last = (ids, px, time.time() - (time.monotonic() - g.t_recv))
                self._log(img, g.t_recv, ids, px)
            except Exception as e:  # a detector exception is counted; the head carries on
                with self.lock:
                    self.errors, self.error_last = self.errors + 1, repr(e)

    def _log(self, img: np.ndarray, t: float, ids: np.ndarray, px: np.ndarray) -> None:
        with self.lock:
            r = self.rec
        if r is None:
            return
        if time.monotonic() > r["until"]:
            self.stop()
            return
        with self.lock:
            if self.rec is not r:
                return
            k = r["count"]
            save = (len(ids) >= LENS_MIN) if r["mode"] == "lens" else (t - r["last_img"] >= IMG_EVERY)
            name = f"{k:06d}.png" if save else None
            if save:
                cv2.imwrite(str(r["dir"] / name), img, [cv2.IMWRITE_PNG_COMPRESSION, 1])
                r["last_img"] = t
            wall = time.time() - (time.monotonic() - t)  # the grab on the wall clock: the host's run ticks are on it
            row = {"k": k, "mono": round(t, 6), "t": round(t - self.t0, 4), "wall": round(wall, 4), "ids": ids.tolist(),
                   "px": np.round(px, 3).tolist(), "img": name}
            r["fh"].write(json.dumps(row) + "\n")
            r["count"] = k + 1

    def record(self, name: str, mode: str, seconds: float) -> dict:
        if not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or not 0 < seconds <= REC_MAX_S:
            raise BadRequest(f"seconds: a number in (0, {REC_MAX_S:g}]")
        if not NAME.match(name):
            raise BadRequest("name: 1 to 40 of a-z 0-9 _ -")
        if mode not in ("plate", "lens"):
            raise BadRequest("mode: plate | lens")
        if self.dead:
            raise Unavailable(self.dead)
        with self.lock:
            if self.rec:
                raise Busy(f"recording {self.rec['name']}: stop it first")
            d = OUT / name
            if d.exists():
                raise Busy(f"{d} exists: choose another name (recordings are never overwritten)")
            d.mkdir(parents=True)
            info = {"name": name, "mode": mode, "seconds": seconds, "started": time.strftime("%Y-%m-%d %H:%M:%S"),
                    "camera": self.src.info, "target": asdict(self.target)}
            (d / "info.json").write_text(json.dumps(info, indent=1))
            self.rec = {"name": name, "mode": mode, "dir": d, "fh": open(d / "rows.jsonl", "w"), "count": 0, "last_img": -1e9,
                        "until": time.monotonic() + seconds}
        return {"ok": True, "msg": f"recording {d} for {seconds:g} s ({mode})"}

    def stop(self) -> dict:
        with self.lock:
            r, self.rec = self.rec, None
        if r is None:
            return {"ok": True, "msg": "not recording"}
        r["fh"].close()
        return {"ok": True, "msg": f"{r['dir']}: {r['count']} frames"}

    def set_profile(self, name: str) -> dict:
        if name not in PROFILES:
            raise BadRequest("profile: " + " | ".join(PROFILES))
        with self.lock:
            if self.rec:
                raise Busy("recording: stop it first")
            if name == self.profile and not self.dead:
                return {"ok": True, "msg": f"already {name}"}
            self.gen += 1
            gen, old, self.profile = self.gen, self.src, name
        old.close()
        try:
            src = self.open_src(name)
        except Exception as e:
            self._die(gen, repr(e))
            return {"ok": False, "msg": f"profile {name}: {e!r}"}
        with self.lock:
            self.src = src
        self._start_grab()
        return {"ok": True, "msg": f"profile {name}"}

    def health(self) -> dict:
        with self.lock:
            ids = self.last[0]
            return {"camera": "dead" if self.dead else "ok", "error": self.dead, "profile": self.profile,
                    "fps": round(self.n / max(time.monotonic() - self.t0, 1e-9), 1), "frames": self.n,
                    "corners": len(ids), "of": len(self.target.corners()), "errors": self.errors,
                    "recording": None if not self.rec else {"name": self.rec["name"], "frames": self.rec["count"]},
                    "subscribers": sum(t is not self.board_tap for t in self.taps)}

    def newest(self) -> dict:
        """The newest detection (ident/skipwatch.py): asking keeps detection at max_fps for 3 s."""
        with self.lock:
            self.watched = time.monotonic() + 3.0
            ids, px, wall = self.last
        return {"wall": round(wall, 4), "ids": ids.tolist(), "px": np.round(px, 3).tolist()}

    def snap(self) -> bytes:
        with self.lock:
            if self.dead:
                raise Unavailable(self.dead)
            img = None if self.frame is None else self.frame.copy()
        if img is None:
            raise Unavailable("no frame yet")
        with self.snap_lock:
            ids, px = detect(self.target, img, self.snap_det)
        out = cv2.cvtColor(img, cv2.COLOR_GRAY2BGR)
        for p in px:
            cv2.circle(out, (int(round(p[0])), int(round(p[1]))), 5, (0, 220, 0), 2)
        cv2.putText(out, f"{len(ids)} corners", (12, 36), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 220, 0), 2)
        return cv2.imencode(".jpg", out, [cv2.IMWRITE_JPEG_QUALITY, 90])[1].tobytes()


def main() -> None:
    ap = argparse.ArgumentParser(description="The board camera's daemon (vision/camd.py).")
    ap.add_argument("--bind", default=BIND)
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument("--exposure-ms", type=float, default=None, help="manual exposure (still frames tolerate auto)")
    ap.add_argument("--square", type=float, default=Target.square, help="the print's measured square, mm")
    ap.add_argument("--max-fps", type=float, default=MAX_FPS, help="frames detected per second (the rest are dropped)")
    ap.add_argument("--cam-fps", type=float, default=PROFILES["board"]["fps"], help="the board profile's camera rate")
    ap.add_argument("--ball-fps", type=float, default=PROFILES["ball"]["fps"], help="the ball profile's camera rate")
    a = ap.parse_args()
    os.nice(NICE)
    cv2.setNumThreads(1)  # no bursts across felix's cores next to the host
    rates = {"board": a.cam_fps, "ball": a.ball_fps}
    camd = Camd(lambda p: open_camera(a.exposure_ms, rates[p]), Target(square=a.square), a.max_fps)
    print(f"camd: {camd.src.info['size']} {camd.src.info['fourcc']} {camd.src.info['fps']:g} fps; http://{a.bind}:{a.port}/status",
          flush=True)

    def watch() -> None:  # the process ends when the camera died: launchd restarts it
        while True:
            time.sleep(0.2)
            if camd.exit:
                os._exit(camd.exit)

    threading.Thread(target=watch, daemon=True, name="watch").start()
    from .camd_http import serve  # the HTTP face imports this module's errors, so it is imported here

    serve(camd, a.bind, a.port)


if __name__ == "__main__":
    main()
