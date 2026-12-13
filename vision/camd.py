"""camd: the board camera's daemon on felix. One process owns the camera (run/camera.owner, vision/camowner.py): HTTP
(vision/camd_http.py) and the ball head's socket (vision/camd_uds.py). Start it once from Terminal.app on felix (macOS gives the
camera only to a process a person allowed: click Allow), leave it open: `uv run --frozen python -m vision.camd`.

A camera that fails or ends marks camd dead and the process exits EXIT_DEAD (launchd KeepAlive restarts it). The board head
detects at MAX_FPS while recording or watched (a /detections that asks to watch), 1 a second otherwise; each frame goes to every tap. A frame is decoded only when a
consumer wants it (the head's next detection is due, a snap or a stream asks): idle, that is about 2 frames a second (#491).
Recordings: <board_dir>/<name>/ (mode video: vision/camd_video.py).
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import json
import logging
import math
import os
import queue
import re
import sys
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict

import cv2
import numpy as np

from core import durable, paths
from hwc.ops.jsonlog import configure, event  # (hwc, not host: vision sits below host in the layers, pyproject [tool.importlinter])

from . import camowner, uvc
from .avsource import FORMATS, AvSource
from .camd_video import Video
from .source import CameraError, Grab, Source, UsbSource
from .tap import TapSource
from .plate import SQUARE, plate_target
from .target import Target, detect, detector

BIND, PORT = paths.bind_addr("camd"), paths.port("camd")  # deploy/ops.json (loopback: pages reach it through the hub)
OUT = paths.board_dir()
IMG_EVERY = 0.5  # s between saved images in mode=plate
LENS_MIN = 20  # corners a lens-mode frame needs to be kept
MAX_FPS = 15.0  # frames detected per second while recording or watched (1 otherwise): the CPU budget of 11-28 (6/s at 56 ms a frame,
# ~0.34 of a felix core: the host faults if it is stalled > 250 ms; 10/s with OpenCV's threads held ~1 core) at vision/target.py's
# one-window detector (19-23 ms a frame on felix loaded, 11-30)
DET_KEEP = 1200  # detections kept for the consumers (a consumer that falls further behind gets a gap, counted)
PNG_QUEUE = 16  # saved images waiting for the writer thread (#491): a full queue drops the image (png_dropped), the detector never waits on a PNG
WAIT_MAX = 2.0  # s: the longest a /detections call waits for a detection it asked past
WATCH_S = 3.0  # s: a consumer's ask keeps detection at MAX_FPS this long
SNAP_WAIT_S = 1.0  # s: snap() waits this long for the frame it asked the grab thread to decode (that second decodes every frame)
PROFILES = {"board": dict(fps=30.0), "ball": dict(fps=120.0)}  # the camera's rate per profile (main: --cam-fps, --ball-fps)
CV2, AV = "cv2", "av:"  # --capture: OpenCV (camd's capture), or AVFoundation asked for a pixel format (vision/avsource.py)
EXIT_DEAD = 3  # the exit when the camera died (launchd KeepAlive restarts it)
CAMERA_RETRY_S = 5.0  # s between tries while no camera is there: a waiting state, not an exit (#527)
_LOG = logging.getLogger("vision.camd")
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


@contextlib.contextmanager
def stderr_quiet():
    """fd 2 to /dev/null for the block: OpenCV prints its failed-open lines to the C-level stderr, which redirect_stderr does not reach."""
    sys.stderr.flush()
    saved = os.dup(2)
    with open(os.devnull, "wb") as null:
        os.dup2(null.fileno(), 2)
    try:
        yield
    finally:
        os.dup2(saved, 2)
        os.close(saved)


def open_camera_quiet(exposure_ms: float | None, fps: float = 30.0, capture: str = CV2) -> Source:
    """open_camera with OpenCV's per-try stderr lines silenced: a camera that is not there is retried every CAMERA_RETRY_S, and the
    reasons are said once, by wait_for_camera (the CameraError text)."""
    with stderr_quiet():
        return open_camera(exposure_ms, fps, capture)


def wait_for_camera(make: Callable[[], Camd], retry_s: float = CAMERA_RETRY_S) -> Camd:
    """The first Camd whose camera opens. A missing camera (CameraError from its open) is a waiting state, not an exit: camd stays up and
    tries again every `retry_s`. One line says the wait began (with the reasons) and one that it ended; the tries in between log nothing.
    Before this, the exit was a crash every 10 s with a traceback each time (#527-#531)."""
    began = None
    while True:
        try:
            return _found(make, began)
        except CameraError as e:
            if began is None:
                began = time.monotonic()
                event(_LOG, logging.WARNING, "camera_wait", f"no camera, waiting (a retry every {retry_s:g} s): {e}")
            time.sleep(retry_s)


def _found(make: Callable[[], Camd], began: float | None) -> Camd:
    camd = make()
    if began is not None:
        event(_LOG, logging.INFO, "camera_found", f"camera found after {time.monotonic() - began:.0f} s")
    return camd


def open_camera(exposure_ms: float | None, fps: float = 30.0, capture: str = CV2) -> Source:
    """The first camera that gives 1280 × 960 MJPG (the DECXIN; felix's own FaceTime camera does not), asked for `fps`. Frames are
    decoded only when wanted (Camd._want): decoding every grabbed frame cost 1.3 cores at 120 fps on felix (2026-11-28), and the USB
    hub is shared with the G474. `capture`: `cv2` (OpenCV, the default) or `av:<format>` (vision/avsource.py, #550's experiment)."""
    errs = []
    for i in range(4):
        try:
            if capture != CV2:
                return AvSource(i, fps=fps, pixel_format=capture.removeprefix(AV))
            return UsbSource(i, fps=fps, exposure_ms=exposure_ms)
        except CameraError as e:
            errs.append(f"{i}: {e}")
    raise CameraError("no 1280x960 camera (is it plugged into felix, and was Allow clicked?): " + "; ".join(errs))


@functools.cache
def _sha() -> str | None:
    """The commit this checkout runs, 12 hex digits: deploy-felix.sh polls /status for the sha it staged (the table's probe). The host's
    /api/deploy reads the same parse: hwc.ops.describe.parse_describe, which source/provenance.py re-exports (tests/test_deploy_info.py)."""
    from source import provenance  # lazy: importing source installs its recorder, which the daemon does not need at start

    return provenance.parse_describe(provenance.commit())[0]


class Camd:
    def __init__(self, open_src: Callable[[str], Source], target: Target, max_fps: float = MAX_FPS, profile: str = "board"):
        self.open_src, self.target, self.period, self.profile = open_src, target, 1.0 / max_fps, profile
        self.det = detector(target)  # the board head's detector: used by work only
        self.snap_det, self.snap_lock = detector(target), threading.Lock()  # snap() has its own: never shared with the head
        self.lock = threading.Lock()  # guards everything below that is written by more than one thread
        self.src = open_src(profile)
        self.frame, self.t, self.n, self.t0 = None, 0.0, 0, time.monotonic()
        self.frame_seq, self.frame_cv = 0, threading.Condition(self.lock)  # frames decoded; snap() waits for a new one
        self.next_due, self.snap_until = 0.0, 0.0  # monotonic: the head's next detection is due; a snap is asked until (read lock-free)
        self.rec: dict | None = None
        self.video: Video | None = None
        self.seq = 0  # the last detection's number (consumers ask for the ones after theirs)
        self.dets: deque[dict] = deque(maxlen=DET_KEEP)  # {seq, mono (the grab's arrival, host monotonic), wall, ids, px}
        self.cv = threading.Condition(self.lock)  # a detection notifies: /detections waits on it
        self.wake = threading.Event()  # a consumer asked: the next frame is detected, not the one a 1 s timer lets through
        self.watched = 0.0  # monotonic: a consumer asked until then (frames are detected at max_fps, not 1/s)
        self.dead: str | None = None
        self.exit = 0  # the process exit code once the camera died (EXIT_DEAD), else 0
        self.errors = 0  # detector exceptions (the head carries on)
        self.gen = 0  # the camera generation: a closed source's thread must not kill the new one
        self.taps: list[TapSource] = []
        self.png_q: queue.Queue = queue.Queue(maxsize=PNG_QUEUE)  # (path, image) for the writer thread
        self.png_dropped = self.png_failed = 0  # saved images dropped (queue full) and not written (the writer's error); guarded by lock
        threading.Thread(target=self._png_writer, daemon=True, name="png").start()
        self.board_tap = self.tap()
        self._start_grab()
        threading.Thread(target=self.work, args=(self.board_tap,), daemon=True, name="work").start()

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

    def _want(self) -> bool:
        """Is the frame in hand to be decoded? Yes when the head's next detection falls within a frame's time (the frame it will
        use), a wake or a snap asks, or a stream tap reads every frame. Plain attribute reads only: the source calls this with its
        lock held, and that lock must never be taken under this one (#491)."""
        now = time.monotonic()
        return now + self.period >= self.next_due or self.wake.is_set() or now < self.snap_until or any(t is not self.board_tap for t in self.taps)

    def _grab(self, src: Source, gen: int) -> None:
        nones = 0
        try:
            while True:
                g = src.read(self._want)
                if g is None:
                    nones += 1
                    if nones >= DEATH_NONES:
                        return self._die(gen, "camera stream ended")
                    continue
                nones = 0
                img = None if g.image is None else gray(g.image)
                with self.lock:
                    if gen != self.gen:
                        return
                    self.t, self.n = g.t_recv, self.n + 1
                    if img is not None:
                        self.frame, self.frame_seq = img, self.frame_seq + 1
                        self.frame_cv.notify_all()
                    taps = list(self.taps)
                for t in taps:
                    t.put(Grab(img, g.t_recv, g.t_capture, g.index))
        except Exception as e:  # noqa: BLE001 CameraError and anything else: the camera is gone
            self._die(gen, repr(e))

    def _die(self, gen: int, why: str) -> None:
        with self.lock:
            if gen != self.gen or self.dead:
                return
            self.dead, self.exit = why, EXIT_DEAD
            taps, self.taps = self.taps, []
        # the fatal line the crash report quotes (#527: the exit had no reason on record): written before the process exits
        event(_LOG, logging.CRITICAL, "fatal", f"camera died: {why}; camd exits {EXIT_DEAD}")
        for t in taps:
            t.close()

    def work(self, tap: TapSource) -> None:
        due = last = -math.inf
        while (g := tap.read()) is not None:
            now = time.monotonic()
            if self.wake.is_set():  # asked since the last frame: the 1 s idle wait ends, the rate's spacing holds (a consumer that
                self.wake.clear()  # asks without pause made every frame detected, 25/s at 15 asked, 11-30: the CPU budget gone)
                due = min(due, last + self.period)
                self.next_due = due
            if now < due or g.image is None:  # (not decoded: it came while nothing was due; the grab thread decodes from `due` on)
                continue
            with self.lock:
                busy = self.rec is not None or now < self.watched
            last, due = now, now + (self.period if busy else 1.0)
            self.next_due = due
            try:
                img = gray(g.image)
                ids, px = detect(self.target, img, self.det)
                with self.cv:
                    self.seq += 1
                    self.dets.append({"seq": self.seq, "mono": g.t_recv, "wall": time.time() - (time.monotonic() - g.t_recv), "ids": ids, "px": px})
                    self.cv.notify_all()
                self.log_frame(img, g.t_recv, ids, px)
            except Exception:  # noqa: BLE001 a detector exception is counted; the head carries on
                with self.lock:
                    self.errors += 1

    def _png_writer(self) -> None:
        """The saved images are written here, not on the detector thread (#491: the detector wrote each PNG under its lock). A write that fails
        is counted (png_failed); the writer goes on."""
        while True:
            path, img = self.png_q.get()
            try:
                ok = cv2.imwrite(path, img, [cv2.IMWRITE_PNG_COMPRESSION, 1])
            except Exception:  # noqa: BLE001 -- one image lost is counted; the writer goes on
                ok = False
            if not ok:
                with self.lock:
                    self.png_failed += 1

    def log_frame(self, img: np.ndarray, t: float, ids: np.ndarray, px: np.ndarray) -> None:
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
                try:
                    self.png_q.put_nowait((str(r["dir"] / name), img))
                    r["last_img"] = t
                except queue.Full:  # the writer is behind: the row says no image (img null), png_dropped counts it
                    self.png_dropped += 1
                    name = None
            wall = time.time() - (time.monotonic() - t)  # the grab on the wall clock: the host's run ticks are on it
            row = {
                "k": k,
                "mono": round(t, 6),
                "t": round(t - self.t0, 4),
                "wall": round(wall, 4),
                "ids": ids.tolist(),
                "px": np.round(px, 3).tolist(),
                "img": name,
            }
            r["fh"].write(json.dumps(row) + "\n")
            r["count"] = k + 1

    def record(self, name: str, mode: str, seconds: float) -> dict:
        if not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or not 0 < seconds <= REC_MAX_S:
            raise BadRequest(f"seconds: a number in (0, {REC_MAX_S:g}]")
        if not NAME.match(name):
            raise BadRequest("name: 1 to 40 of a-z 0-9 _ -")
        if mode not in ("plate", "lens", "video"):
            raise BadRequest("mode: plate | lens | video")
        if self.dead:
            raise Unavailable(self.dead)
        if mode == "video":
            return self._record_video(name, seconds)
        with self.lock:
            if self.rec:
                raise Busy(f"recording {self.rec['name']}: stop it first")
            d = OUT / name
            if d.exists():
                raise Busy(f"{d} exists: choose another name (recordings are never overwritten)")
            d.mkdir(parents=True)
            info = {
                "name": name,
                "mode": mode,
                "seconds": seconds,
                "started": time.strftime("%Y-%m-%d %H:%M:%S"),
                "camera": self.src.info,
                "target": asdict(self.target),
            }
            durable.replace_file(d / "info.json", json.dumps(info, indent=1).encode())
            self.rec = {
                "name": name,
                "mode": mode,
                "dir": d,
                "fh": open(d / "rows.jsonl", "w"),
                "count": 0,
                "last_img": -1e9,
                "until": time.monotonic() + seconds,
            }
        return {"ok": True, "msg": f"recording {d} for {seconds:g} s ({mode})"}

    def _record_video(self, name: str, seconds: float) -> dict:
        d = OUT / name
        if (self.video and self.video.running()) or d.exists():
            raise Busy(f"a video is being recorded, or {d} exists (recordings are never overwritten)")
        d.mkdir(parents=True)
        self.video = Video(self, d, seconds)
        return {"ok": True, "msg": f"recording {d} for {seconds:g} s (video)"}

    def stop(self, mode: str | None = None) -> dict:
        """Ends the board recording and the video; mode "video": the video only."""
        video, self.video = self.video, None
        said = video.stop() if video else None
        if mode == "video":
            return {"ok": True, "msg": said or "no video"}
        with self.lock:
            r, self.rec = self.rec, None
        if r is None:
            return {"ok": True, "msg": said or "not recording"}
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
        except Exception as e:  # noqa: BLE001 returned in the reply's msg
            self._die(gen, repr(e))
            return {"ok": False, "msg": f"profile {name}: {e!r}"}
        with self.lock:
            self.src = src
        self._start_grab()
        return {"ok": True, "msg": f"profile {name}"}

    def health(self) -> dict:
        sha = _sha()  # a subprocess, once per process: outside the lock
        with self.lock:
            corners = len(self.dets[-1]["ids"]) if self.dets else 0
            return {
                "camera": "dead" if self.dead else "ok",
                "error": self.dead,
                "profile": self.profile,
                "camera_params": self.src.info.get("uvc"),  # what the camera answered to the exposure/gain camd set (vision/uvc.py); None: its own auto
                "fps": round(self.n / max(time.monotonic() - self.t0, 1e-9), 1),
                "frames": self.n,
                "corners": corners,
                "of": int(self.target.usable().sum()),  # the corners that are printed (a plate board prints 137 of its 289)
                "errors": self.errors,
                "png_dropped": self.png_dropped,
                "png_failed": self.png_failed,
                "detections": self.seq,
                "recording": None if not self.rec else {"name": self.rec["name"], "frames": self.rec["count"]},
                "subscribers": sum(t is not self.board_tap for t in self.taps),
                "video": {"name": self.video.dir.name, "frames": self.video.frames} if self.video and self.video.running() else None,
                "sha": sha,
            }

    def detections(self, since: int | None = None, wait: float = 0.0, watch: bool = True) -> dict:
        """The detections after number `since` (oldest first), each {seq, mono, wall, ids, px}; `head` is the newest number.
        since None: no list, the head only (a consumer starts from now). Waits up to `wait` s (≤ WAIT_MAX) for one. A consumer that
        fell behind the ring gets the oldest kept and `gap` (the detections it missed). Asking with `watch` keeps detection at max_fps for
        WATCH_S; without it the consumer takes what the idle rate gives (#491: a hub at rest polled and so held the full rate for good)."""
        if wait < 0 or wait > WAIT_MAX:
            raise BadRequest(f"wait: a number in [0, {WAIT_MAX:g}]")
        with self.cv:
            if watch:
                self.watched = time.monotonic() + WATCH_S
                self.wake.set()
            if since is not None and wait > 0:
                self.cv.wait_for(lambda: self.seq > since or self.dead is not None, wait)
            if self.dead:
                raise Unavailable(self.dead)
            head = self.seq
            if since is None:
                return {"head": head, "gap": 0, "dets": []}
            if since > head:
                raise BadRequest(f"since {since} is past the head {head}")
            kept = [d for d in self.dets if d["seq"] > since]
            gap = max(0, (kept[0]["seq"] if kept else head + 1) - since - 1)
        return {
            "head": head,
            "gap": gap,
            "dets": [
                {"seq": d["seq"], "mono": round(d["mono"], 6), "wall": round(d["wall"], 4), "ids": d["ids"].tolist(), "px": np.round(d["px"], 3).tolist()}
                for d in kept
            ],
        }

    def snap(self) -> bytes:
        with self.lock:
            if self.dead:
                raise Unavailable(self.dead)
            self.snap_until = time.monotonic() + SNAP_WAIT_S  # the frames that come now are decoded: the next one is the snap's
            seq = self.frame_seq
            self.frame_cv.wait_for(lambda: self.frame_seq != seq or self.dead, SNAP_WAIT_S)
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
    ap.add_argument("--exposure-ms", type=float, default=None, help="manual exposure (still frames tolerate auto); macOS: uvc-util (vision/uvc.py)")
    ap.add_argument("--gain", type=float, default=None, help="manual gain in the camera's units (macOS, uvc-util only)")
    ap.add_argument("--square", type=float, default=SQUARE, help="the print's measured square, mm")
    ap.add_argument("--max-fps", type=float, default=MAX_FPS, help="frames detected per second (the rest are dropped)")
    ap.add_argument("--cam-fps", type=float, default=PROFILES["board"]["fps"], help="the board profile's camera rate")
    ap.add_argument("--ball-fps", type=float, default=PROFILES["ball"]["fps"], help="the ball profile's camera rate")
    ap.add_argument(
        "--capture",
        default=CV2,
        help="cv2 | av:<format> (" + ", ".join(FORMATS) + "): how frames are captured (#550's experiment: vision/avprobe.py measures them)",
    )
    a = ap.parse_args()
    if a.capture != CV2 and not (a.capture.startswith(AV) and a.capture.removeprefix(AV) in FORMATS):
        ap.error(f"--capture: {CV2} or {AV}<one of {', '.join(FORMATS)}>")
    configure()  # the log lines are JSON on stderr (launchd's .err.log, camd.command's camd.err.log): a fatal line says why it died
    cv2.setNumThreads(1)  # no bursts across felix's cores next to the host
    rates = {"board": a.cam_fps, "ball": a.ball_fps}
    camd = wait_for_camera(
        lambda: Camd(
            lambda p: uvc.open_source(functools.partial(open_camera_quiet, capture=a.capture), a.exposure_ms, a.gain, rates[p]),
            plate_target(a.square),
            a.max_fps,
        )
    )
    print(f"camd: {camd.src.info['size']} {camd.src.info['fourcc']} {camd.src.info['fps']:g} fps; http://{a.bind}:{a.port}/status", flush=True)

    def watch() -> None:  # the process ends when the camera died: launchd restarts it
        while True:
            time.sleep(0.2)
            if camd.exit:
                camowner.leave(camd.exit)

    threading.Thread(target=watch, daemon=True, name="watch").start()
    from .camd_http import serve  # (imports this module's errors: so, here)  # lazy: breaks import cycle
    from .camd_uds import start as uds_start  # lazy: breaks import cycle

    camowner.claim(camd.src.info["source"])  # the camera is camd's: usb:<i> openers refuse (vision/camowner.py)
    uds_start(camd)
    serve(camd, a.bind, a.port)


if __name__ == "__main__":
    # `python -m vision.camd` runs this file as __main__; camd_http catches vision.camd's errors, a second copy of these classes. Run the
    # imported module's main, so the daemon raises the very classes its HTTP face catches (12-05: a BadRequest from __main__ passed its
    # `except BadRequest`, every 400/503 became a dropped connection, and the hub's stream, asking past a restarted camd's head, never recovered).
    from vision.camd import main as _main

    _main()
