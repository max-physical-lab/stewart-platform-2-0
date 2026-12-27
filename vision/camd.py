"""camd: the board camera's daemon on felix. One process owns the camera (run/camera.owner, vision/camowner.py): HTTP
(vision/camd_http.py) and the ball head's socket (vision/camd_uds.py). Start it once from Terminal.app on felix (macOS gives the
camera only to a process a person allowed: click Allow), leave it open: `uv run --frozen python -m vision.camd`.

A camera that fails or ends marks camd dead and the process exits EXIT_DEAD (the loop of deploy/camd.command restarts it). The board head
detects at MAX_FPS while recording or watched (a /detections that asks to watch), one per IDLE_S otherwise; each frame goes to every tap. A frame is decoded only when a
consumer wants it (the head's next detection is due, a snap or a stream asks): idle, that is well under a frame a second (#491, #550). Recordings: <board_dir>/<name>/.
"""

from __future__ import annotations

import argparse
import contextlib
import functools
import logging
import math
import queue
import re
import threading
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict

import cv2
import numpy as np

from core import paths, threadqos

# (hwc, not host: vision sits below host in the layers, pyproject [tool.importlinter])
from hwc.ops.jsonlog import configure, event

from . import camd_age, camd_recorder, camowner, uvc
from .camopen import open_camera_quiet, wait_for_camera
from .camd_age import FrameAgeTracker
from .camd_recorder import BoardRecorder
from .camd_modes import CALIBRATION_EXPOSURE_MS, CALIBRATION_PROFILE, PROFILES, RECORD_MODES
from .camd_video import Video
from .source import Grab, Source
from .tap import TapSource
from .plate import SQUARE, plate_target
from .stickers import STICKERS
from .target import Target, detect, detector

# deploy/ops.json (loopback: other machines reach it through the hub, #1207)
BIND, PORT = paths.bind_addr("camd"), paths.port("camd")
OUT = paths.board_dir()
MAX_FPS = 15.0  # frames detected per second while recording or watched (one per IDLE_S otherwise): the CPU budget of 11-28 (6/s at 56 ms a frame,
IDLE_S = 5.0  # s between detections when nothing records or watches (#550: at 1/s the idle search held ~19% of a core on felix even half-size; a watching consumer ends the wait via the wake)
GRAB_IDLE_S = 0.8  # s the grab thread waits between reads at idle (#550 follow-up): the frame delivery at the camera's rate, not detection, was the remaining idle CPU
# ~0.34 of a felix core: the host faults if it is stalled > 250 ms; 10/s with OpenCV's threads held ~1 core) at vision/target.py's
# one-window detector (19-23 ms a frame on felix loaded, 11-30)
DET_KEEP = 1200  # detections kept for the consumers (a consumer that falls further behind gets a gap, counted)
WAIT_MAX = 2.0  # s: the longest a /detections call waits for a detection it asked past
WATCH_S = 3.0  # s: a consumer's ask keeps detection at MAX_FPS this long
# s: snap() waits this long for the frame it asked the grab thread to decode (that second decodes every frame)
SNAP_WAIT_S = 1.0
EXIT_DEAD = 3  # the exit when the camera died (deploy/camd.command starts it again)
frame_age_bound = camd_age.frame_age_bound  # re-exported: callers name it on this module
frame_age_summary = camd_age.frame_age_summary
PNG_QUEUE = camd_recorder.PNG_QUEUE
_LOG = logging.getLogger("vision.camd")
DEATH_NONES = 5  # consecutive empty reads before the stream counts as ended
REC_MAX_S = 600.0
NAME = re.compile(r"^[a-z0-9_-]{1,40}$")
# Two targets place the plate: the board (on for calibration) and the stickers (always on, #1030). Each frame is searched for the one in view
# (`primary`); the other is probed at most every PROBE_S. The board wins whenever it shows SEEN corners (one marker; its calibrations record
# every frame's corners, and the stickers stay in view around it); the stickers take over when they show SEEN and the board does not. Both
# on every frame cost +80 % (12 bench frames, 1280×960: board 53 ms, stickers 41 ms a frame, median, one thread): the head's CPU budget (MAX_FPS).
PROBE_S, SEEN = 1.0, 4


class BadRequest(ValueError):
    """The request is wrong (400)."""


class Busy(RuntimeError):
    """The daemon is doing something else (409): a recording, a name taken."""


class Unavailable(RuntimeError):
    """The camera is down, or has no frame yet (503)."""


def gray(img: np.ndarray) -> np.ndarray:
    return img if img.ndim == 2 else cv2.cvtColor(img, cv2.COLOR_BGR2GRAY)


@functools.cache
def _sha() -> str | None:
    """The commit this checkout runs, 12 hex digits: deploy-felix.sh polls /status for the sha it staged (the table's probe). The host's
    /api/deploy reads the same parse: hwc.ops.describe.parse_describe, which source/provenance.py re-exports (tests/test_deploy_info.py)."""
    # lazy: importing source installs its recorder, which the daemon does not need at start
    from source import provenance

    return provenance.parse_describe(provenance.commit())[0]


class Camd:
    def __init__(
        self, open_src: Callable[[str], Source], target: Target, max_fps: float = MAX_FPS, profile: str = "board"
    ):
        self.open_src, self.target, self.period, self.profile = open_src, target, 1.0 / max_fps, profile
        self.det = detector(target)  # the board head's detector: used by work only
        self.sdet = detector(STICKERS)  # the plate's stickers (vision/stickers.py, #1030): the head's second detector
        # the target searched every frame, and when the other is next (PROBE_S)
        self.primary, self.probe_due = "board", 0.0
        # snap() has its own: never shared with the head
        self.snap_det, self.snap_lock = detector(target), threading.Lock()
        self.lock = threading.Lock()  # guards everything below that is written by more than one thread
        self.profile_lock = threading.Lock()  # serializes reopen and record admission
        self.src = open_src(profile)
        self.frame, self.t, self.n, self.t0 = None, 0.0, 0, time.monotonic()
        self.frame_seq, self.frame_cv = 0, threading.Condition(self.lock)  # frames decoded; snap() waits for a new one
        # monotonic: the head's next detection is due; a snap is asked until (read lock-free)
        self.next_due, self.snap_until = 0.0, 0.0
        self.video: Video | None = None
        # who holds the ball stream (hold_ball; under profile_lock): above 0 the camera stays on the ball profile
        self.balls = 0
        # "board", asked while recording (the last ball-stream holder left): taken at recording end (#1180)
        self.home: str | None = None
        self.seq = 0  # the last detection's number (consumers ask for the ones after theirs)
        # {seq, mono (the grab's arrival, host monotonic), wall, ids, px, sids, spx}
        self.dets: deque[dict] = deque(maxlen=DET_KEEP)
        self.cv = threading.Condition(self.lock)  # a detection notifies: /detections waits on it
        # a consumer asked: the next frame is detected, not the one a 1 s timer lets through
        self.wake = threading.Event()
        self.watched = 0.0  # monotonic: a consumer asked until then (frames are detected at max_fps, not 1/s)
        self.dead: str | None = None
        self.exit = 0  # the process exit code once the camera died (EXIT_DEAD), else 0
        self.errors = 0  # detector exceptions (the head carries on)
        self.frame_ages = FrameAgeTracker()  # the frame ages at detection (#1272 chain), owned with their lock
        self.gen = 0  # the camera generation: a closed source's thread must not kill the new one
        self.taps: list[TapSource] = []
        # the board recording owns its state, file and writer; clock=time, so a patched camd.time covers recording
        self.board_recorder = BoardRecorder(self.t0, self._stop_board, clock=time)
        self.board_tap = self.tap()
        self._start_grab()
        threading.Thread(target=self.work, args=(self.board_tap,), daemon=True, name="work").start()

    # The board recording's state, owned by BoardRecorder: these keep the names its readers use
    # (health, the UDS recording refusal, the PNG tests pinning a recording of their own dict).
    @property
    def rec(self) -> dict | None:
        return self.board_recorder.rec

    @rec.setter
    def rec(self, value: dict | None) -> None:
        self.board_recorder.rec = value

    @property
    def png_q(self) -> queue.Queue:
        return self.board_recorder.png_q

    @property
    def png_dropped(self) -> int:
        return self.board_recorder.png_dropped

    @property
    def png_failed(self) -> int:
        return self.board_recorder.png_failed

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
        return (
            now + self.period >= self.next_due
            or self.wake.is_set()
            or now < self.snap_until
            or any(t is not self.board_tap for t in self.taps)
        )

    def _grab_idle(self) -> bool:
        """Nothing wants the stream now (no recording, no watch, no snap, no stream tap): the grab
        thread waits between reads instead of draining the camera at its rate (#550). Plain reads,
        like `_want`."""
        now = time.monotonic()
        return (
            self.rec is None
            and now >= self.watched
            and now >= self.snap_until
            and all(t is self.board_tap for t in self.taps)
        )

    def _grab(self, src: Source, gen: int) -> None:
        threadqos.interactive()  # its frames feed the balance loop (#2149)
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
                if self._grab_idle():
                    self.wake.wait(GRAB_IDLE_S)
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
            if (
                self.wake.is_set()
            ):  # asked since the last frame: the 1 s idle wait ends, the rate's spacing holds (a consumer that
                self.wake.clear()  # asks without pause made every frame detected, 25/s at 15 asked, 11-30: the CPU budget gone)
                due = min(due, last + self.period)
                self.next_due = due
            if (
                now < due or g.image is None
            ):  # (not decoded: it came while nothing was due; the grab thread decodes from `due` on)
                continue
            with self.lock:
                busy = self.rec is not None or now < self.watched
            last, due = now, now + (self.period if busy else IDLE_S)
            self.next_due = due
            try:
                img = g.image  # the grab loop normalizes all tap frames
                cap, stamp = self.note_frame(g, now)
                (ids, px), (sids, spx) = self.targets(img, now, busy)
                with self.cv:
                    self.seq += 1
                    wall = time.time() - (time.monotonic() - g.t_recv)
                    self.dets.append(
                        {
                            "seq": self.seq,
                            "mono": g.t_recv,
                            "cap": cap,
                            "stamp": stamp,
                            "wall": wall,
                            "ids": ids,
                            "px": px,
                            "sids": sids,
                            "spx": spx,
                        }
                    )
                    self.cv.notify_all()
                self.log_frame(img, g.t_recv, ids, px, sids, spx)
            except Exception:  # noqa: BLE001 a detector exception is counted; the head carries on
                with self.lock:
                    self.errors += 1

    def _frame_age(self) -> dict:
        """frame_age_ms for health(): the age summary and its bound. Called under self.lock."""
        return self.frame_ages.frame_age(self.src.info)

    def note_frame(self, g: Grab, now: float) -> tuple[float | None, str]:
        """The frame's age at detection, from its capture when the driver stamps it (`stamp` "driver"), else from its receipt
        ("host": the age then misses the exposure, which ident/camlatency measures). Returns the row's (cap, stamp)."""
        return self.frame_ages.note(g, now)

    def targets(
        self, img: np.ndarray, now: float, busy: bool = True
    ) -> tuple[tuple[np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray]]:
        """The targets in one frame (see `_targets`); at the idle rate (not busy: nobody recording
        or watching, #550) the searches run on a half-size frame and the pixels are scaled back --
        the full-size search at 1/s was the idle CPU with no subscriber. Busy is full size."""
        if busy or img.shape[0] < 64 or img.shape[1] < 64:
            return self._targets(img, now)
        small = cv2.resize(img, (img.shape[1] // 2, img.shape[0] // 2), interpolation=cv2.INTER_AREA)
        (b_ids, b_px), (s_ids, s_px) = self._targets(small, now)
        scale = np.array([img.shape[1] / small.shape[1], img.shape[0] / small.shape[0]])
        return (b_ids, b_px * scale), (s_ids, s_px * scale)

    def _targets(
        self, img: np.ndarray, now: float
    ) -> tuple[tuple[np.ndarray, np.ndarray], tuple[np.ndarray, np.ndarray]]:
        """((ids, px) of the board, (ids, px) of the stickers, ids 4·m + c) in one frame: the primary target's, and the other's when its probe is due
        (else none). The board is the primary whenever it shows SEEN corners, the stickers when they do and it does not."""
        none = (np.zeros(0, int), np.zeros((0, 2)))
        probe = now >= self.probe_due
        self.probe_due = now + PROBE_S if probe else self.probe_due
        board = detect(self.target, img, self.det) if self.primary == "board" or probe else none
        stick = detect(STICKERS, img, self.sdet) if self.primary == "stickers" or probe else none
        self.primary = "board" if len(board[0]) >= SEEN else "stickers" if len(stick[0]) >= SEEN else self.primary
        return board, stick

    def log_frame(self, img: np.ndarray, t: float, ids: np.ndarray, px: np.ndarray, sids=None, spx=None) -> None:
        self.board_recorder.log_frame(img, t, ids, px, sids, spx)

    def record(self, name: str, mode: str, seconds: float) -> dict:
        with self.profile_lock:
            return self._record(name, mode, seconds)

    def _record(self, name: str, mode: str, seconds: float) -> dict:
        if not isinstance(seconds, (int, float)) or not math.isfinite(seconds) or not 0 < seconds <= REC_MAX_S:
            raise BadRequest(f"seconds: a number in (0, {REC_MAX_S:g}]")
        if not NAME.match(name):
            raise BadRequest("name: 1 to 40 of a-z 0-9 _ -")
        if mode not in RECORD_MODES:
            raise BadRequest("mode: " + " | ".join(RECORD_MODES))
        if self.dead:
            raise Unavailable(self.dead)
        if self.profile == CALIBRATION_PROFILE:
            raise Busy("camera calibration is using the camera")
        if mode == "video":
            return self._record_video(name, seconds)
        try:
            d = self.board_recorder.start(
                name, mode, seconds, out_dir=OUT, camera_info=self.src.info, target_info=asdict(self.target)
            )
        except camd_recorder.Busy as e:
            raise Busy(str(e)) from None
        return {"ok": True, "msg": f"recording {d} for {seconds:g} s ({mode})"}

    def _record_video(self, name: str, seconds: float) -> dict:
        d = OUT / name
        if (self.video and self.video.running()) or d.exists():
            raise Busy(f"a video is being recorded, or {d} exists (recordings are never overwritten)")
        d.mkdir(parents=True)
        self.video = Video(self, d, seconds)
        return {"ok": True, "msg": f"recording {d} for {seconds:g} s (video)"}

    def recording(self) -> bool:
        """A board recording, or a video still running: the camera's profile is theirs until they end (#1180)."""
        return self.rec is not None or (self.video is not None and self.video.running())

    def settle(self) -> None:
        """A recording ended: the profile asked meanwhile (`home`) is taken now, when nothing records any more."""
        with self.lock:
            home, self.home = (None, self.home) if self.recording() else (self.home, None)
        if home:
            with contextlib.suppress(Busy):  # (somebody has the camera again: it goes home after them)
                self.set_profile(home)

    def _stop_board(self, expected: dict | None = None) -> str | None:
        """An expired frame can only end the recording it belonged to."""
        said = self.board_recorder.stop(expected)
        if said is None:
            return None
        self.settle()
        return said

    def stop(self, mode: str | None = None) -> dict:
        """Ends the board recording and the video; mode "video": the video only."""
        video, self.video = self.video, None
        said = video.stop() if video else None
        board = self._stop_board() if mode != "video" else None
        if board is None:
            self.settle()
        return {"ok": True, "msg": board or said or ("no video" if mode == "video" else "not recording")}

    def hold_ball(self) -> None:
        """One more reader of the ball stream: the camera is on the ball profile until the last one calls release_ball. Busy: something
        else has the camera; Unavailable: it is gone."""
        with self.profile_lock:
            if not self.dead:
                self._set_profile("ball")
            if self.dead:
                raise Unavailable(self.dead)
            self.balls += 1

    def release_ball(self) -> None:
        with self.profile_lock:
            self.balls -= 1
            with contextlib.suppress(Busy):  # (another reader has it, or a recording: `home` is taken at its end)
                self._set_profile("board")

    def set_profile(self, name: str) -> dict:
        with self.profile_lock:
            return self._set_profile(name)

    def _set_profile(self, name: str) -> dict:
        if name not in PROFILES and name != CALIBRATION_PROFILE:
            raise BadRequest("profile: " + " | ".join(PROFILES))
        with self.lock:
            if name == self.profile and not self.dead:
                return {"ok": True, "msg": f"already {name}"}
            self._check_calibration_profile(name)
            if self.balls:  # (nothing is kept for their end: the last one gives the camera back to the board)
                raise Busy("a reader has the ball stream (sense, balance): stop the reads first")
            if self.recording():  # (#1180: a video too; board, asked by nobody waiting, is kept for the end: a refused ball asker asks again)
                self.home = "board" if name == "board" else self.home
                raise Busy("recording: stop it first")
            self.gen += 1
            gen, old, self.profile, was = self.gen, self.src, name, self.profile
        event(_LOG, logging.INFO, "profile", f"camera profile {was} -> {name}")
        try:
            old.close()
        except Exception as e:  # noqa: BLE001 the switch goes on to the new camera; a half switch leaves no camera at all
            event(_LOG, logging.WARNING, "profile", f"closing the {was} camera failed ({e!r}); opening {name} anyway")
        try:
            src = self.open_src(name)
        except Exception as e:  # noqa: BLE001 returned in the reply's msg
            self._die(gen, repr(e))
            return {"ok": False, "msg": f"profile {name}: {e!r}"}
        with self.lock:
            self.src = src
        self._start_grab()
        return {"ok": True, "msg": f"profile {name}"}

    def _check_calibration_profile(self, name: str) -> None:
        if name == CALIBRATION_PROFILE and self.profile != "board":
            raise Busy("camera calibration needs the board profile; finish the ball camera session first")
        if self.profile == CALIBRATION_PROFILE and name != "board":
            raise Busy("camera calibration is using the camera")

    def health(self) -> dict:
        sha = _sha()  # a subprocess, once per process: outside the lock
        with self.lock:
            by_name: dict[str, list[threading.Thread]] = {}
            # (several share a name: a subscriber per vision thread, two grabs at a switch)
            for t in threading.enumerate():
                by_name.setdefault(t.name, []).append(t)
            corners = len(self.dets[-1]["ids"]) if self.dets else 0
            rec = self.rec  # once: stop/start run under the recorder's lock, not this one, so a second read could see a different recording (or none)
            return {
                "frame_age_ms": self._frame_age(),
                "camera": "dead" if self.dead else "ok",
                "error": self.dead,
                "profile": self.profile,
                "camera_params": self.src.info.get(
                    "uvc"
                ),  # what the camera answered to the exposure/gain camd set (vision/uvc.py); None: its own auto
                "fps": round(self.n / max(time.monotonic() - self.t0, 1e-9), 1),
                "frames": self.n,
                "corners": corners,
                "of": int(
                    self.target.usable().sum()
                ),  # the corners that are printed (a plate board prints 137 of its 289)
                "errors": self.errors,
                "png_dropped": self.png_dropped,
                "png_failed": self.png_failed,
                "detections": self.seq,
                "recording": None if rec is None else {"name": rec["name"], "frames": rec["count"]},
                "subscribers": sum(t is not self.board_tap for t in self.taps),
                "video": {"name": self.video.dir.name, "frames": self.video.frames}
                if self.video and self.video.running()
                else None,
                "sha": sha,
                "wrong_release": paths.wrong_release(),  # (read each time: a deploy moves the link under a running camd)
                "priority": threadqos.priority(),  # the asked thread's, as every thread's of camd's own (37; 31: core/threadqos.py's warning)
                "thread_priorities": {
                    name: [threadqos.priority_of(t) for t in by_name.get(name, [])] for name in ("grab", "vision")
                },  # (each thread by name, all of them: grab and vision at user-interactive, core/threadqos.py `interactive`)
                "capture_queue_priority": self.src.info.get(
                    "queue_priority"
                ),  # 46: vision/avsource.py's queue; None on the OpenCV path
                "frames_passed_over": self.src.info.get(
                    "passed_over"
                ),  # replaced before the grab thread took them, since the camera opened
            }

    def detections(self, since: int | None = None, wait: float = 0.0, watch: bool = True) -> dict:
        """The detections after number `since` (oldest first), each {seq, mono, wall, ids, px, sids, spx} (the board's corners, the stickers');
        `head` is the newest number.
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
                {
                    "seq": d["seq"],
                    "mono": round(d["mono"], 6),
                    "wall": round(d["wall"], 4),
                    "ids": d["ids"].tolist(),
                    "px": np.round(d["px"], 3).tolist(),
                    "sids": d["sids"].tolist(),
                    "spx": np.round(d["spx"], 3).tolist(),
                }
                for d in kept
            ],
        }

    def snap(self) -> bytes:
        with self.lock:
            if self.dead:
                raise Unavailable(self.dead)
            # the frames that come now are decoded: the next one is the snap's
            self.snap_until = time.monotonic() + SNAP_WAIT_S
            self.wake.set()  # (end the grab thread's idle wait, if it is in one)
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


def profile_uvc(
    args: argparse.Namespace,
) -> tuple[dict[str, float | None], dict[str, float | None]]:
    """Per-profile (exposure_ms, gain) maps for board and ball, falling back to --exposure-ms / --gain."""
    exposures = {
        "board": args.board_exposure_ms if args.board_exposure_ms is not None else args.exposure_ms,
        "ball": args.ball_exposure_ms if args.ball_exposure_ms is not None else args.exposure_ms,
    }
    gains = {
        "board": args.board_gain if args.board_gain is not None else args.gain,
        "ball": args.ball_gain if args.ball_gain is not None else args.gain,
    }
    return exposures, gains


def main() -> None:
    ap = argparse.ArgumentParser(description="The board camera's daemon (vision/camd.py).")
    ap.add_argument("--bind", default=BIND)
    ap.add_argument("--port", type=int, default=PORT)
    ap.add_argument(
        "--exposure-ms",
        type=float,
        default=None,
        help="manual exposure (still frames tolerate auto); macOS: uvc-util (vision/uvc.py)",
    )
    ap.add_argument("--gain", type=float, default=None, help="manual gain in the camera's units (macOS, uvc-util only)")
    ap.add_argument(
        "--ball-exposure-ms",
        type=float,
        default=None,
        help="manual exposure for the ball profile (overrides --exposure-ms)",
    )
    ap.add_argument(
        "--ball-gain",
        type=float,
        default=None,
        help="manual gain for the ball profile (overrides --gain)",
    )
    ap.add_argument(
        "--board-exposure-ms",
        type=float,
        default=None,
        help="manual exposure for the board profile (overrides --exposure-ms)",
    )
    ap.add_argument(
        "--board-gain",
        type=float,
        default=None,
        help="manual gain for the board profile (overrides --gain)",
    )
    ap.add_argument("--square", type=float, default=SQUARE, help="the print's measured square, mm")
    ap.add_argument("--max-fps", type=float, default=MAX_FPS, help="frames detected per second (the rest are dropped)")
    ap.add_argument("--cam-fps", type=float, default=PROFILES["board"]["fps"], help="the board profile's camera rate")
    ap.add_argument("--ball-fps", type=float, default=PROFILES["ball"]["fps"], help="the ball profile's camera rate")
    a = ap.parse_args()
    configure()  # the log lines are JSON on stderr (camd.command's camd.err.log): a fatal line says why it died
    cv2.setNumThreads(1)  # no bursts across felix's cores next to the host
    threadqos.install("real")  # before any thread starts: the REAL balance loop waits for these frames (#1928)
    rates = {"board": a.cam_fps, "ball": a.ball_fps}
    exposures, gains = profile_uvc(a)
    rates[CALIBRATION_PROFILE] = rates["board"]
    exposures[CALIBRATION_PROFILE] = CALIBRATION_EXPOSURE_MS
    gains[CALIBRATION_PROFILE] = gains["board"]
    camd = wait_for_camera(
        lambda: Camd(
            lambda p: uvc.open_source(
                open_camera_quiet,
                exposures[p],
                gains[p],
                rates[p],
            ),
            plate_target(a.square),
            a.max_fps,
        )
    )
    print(
        f"camd: {camd.src.info['size']} {camd.src.info['fourcc']} {camd.src.info['fps']:g} fps; http://{a.bind}:{a.port}/status",
        flush=True,
    )

    if why := paths.wrong_release():
        event(_LOG, logging.ERROR, "wrong_release", why)

    def watch() -> None:  # the process ends when the camera died: camd.command restarts it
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
