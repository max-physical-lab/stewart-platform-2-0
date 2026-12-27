"""The real camera as the host's `Sensor`: frames out of a thread, as `hw.camera.Frame`.

`VisionSensor` reads a `Source` (vision/source.py: USB or a video) on its own thread, runs the `Detector` on each
frame, and queues `Frame(t, ready, px, truth, d_px=…)` in the units plant/sensor.py documents: `t` the exposure
(host clock, s), `ready` when the host has it (after detection), `px` the ball center's pixel (the model's convention,
None: not seen, below the confidence floor, or not yet CONFIRM frames in a row), `d_px` the apparent diameter. `truth` is NaN (the real machine has no truth)
and `xy` stays for the host's own reading (host/session/modes.py Balance). The host polls `update()` each tick exactly as it does
a simulated `Sensor` (host/session/runner.py), and the filters see nothing different.

Stamps: `t` = the driver's capture stamp (mapped to the host clock) else the receive time, minus `stamp_lag`: the delay
between the true exposure and that stamp, **measured** (ident/camlatency.py), 0 until then. `ready` is the clock when the
detection finished (a virtual source: its arrival time). The last stamp used is kept in `stamp` ("driver" | "host").
A camera that dies is an error at the next `update()`, not a ball that is never seen. The queue is bounded: a host that
stops polling loses the oldest frames (counted), never blocks the camera.
"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Callable, Sequence

import cv2
import numpy as np

from control.ballgate import R_MM, V_MAX
from core import threadqos
from hw.camera import Camera
from hw.camera import Frame

from .clockmap import Anchor
from .detect import STILL_PX, Detection, Detector, DetectorSpec
from .source import Grab, Source

NO_TRUTH = np.full(2, np.nan)  # Frame.truth: the real machine has none
MAX_GAP = 0.06  # s: a ball that the frames since have missed for longer than this is searched for, not tracked
SPOTS = 16  # the room's outlines kept, the newest
CHECK_S = 1.0  # s between looks at one spot: is its outline still there
GONE = 3  # looks without it: the spot is forgotten
# A ball is told only once CONFIRM frames in a row had it, each where the one before said (within half its diameter, its size within a
# third): a search's false outline is seldom there twice (#1040). One told less than HOLD ago and back where it was is the same ball.
# A frame later than HOLD confirms nothing; it only says where the next one is to look.
CONFIRM = 2
HOLD = 0.5  # s
NEAR_PX, NEAR_D = 0.5, 4 / 3


def _same(det: Detection, ref: Sequence[float]) -> bool:
    """det is at ref = (u, v, d px), about."""
    return bool(
        np.hypot(det.px[0] - ref[0], det.px[1] - ref[1]) <= NEAR_PX * ref[2]
        and 1 / NEAR_D <= det.d_px / ref[2] <= NEAR_D
    )


def _reach(a: tuple[float, float, float, float], b: tuple[float, float, float, float]) -> bool:
    """The ball seen at a = (t, u, v, d px) can be the one at b: as big, about, and no farther than the fastest ball gets (the smallest one's
    diameter for the scale, which gives the most px for a mm)."""
    far = V_MAX * (b[0] - a[0]) * a[3] / (2 * R_MM[0])
    return bool(np.hypot(b[1] - a[1], b[2] - a[2]) <= far and 1 / NEAR_D <= b[3] / a[3] <= NEAR_D)


def _gray(g: Grab) -> np.ndarray:
    """The frame's gray image. The sensor reads with the default `want` of `Source.read`, so every frame arrives decoded."""
    assert g.image is not None
    return g.image if g.image.ndim == 2 else cv2.cvtColor(g.image, cv2.COLOR_BGR2GRAY)


class VisionSensor:
    def __init__(
        self,
        source: Source,
        cam: Camera,
        detector: Detector | None = None,
        clock: Callable[[], float] | None = None,
        stamp_lag: float = 0.0,
        queue_max: int = 16,
        decoys: Callable[[float], np.ndarray | None] | None = None,
        keep: int = 0,
        autostart: bool = True,
        probe: Callable[[np.ndarray, Frame, Grab], None] | None = None,
        exposure_s: float = 0.0,
        realtime: bool = False,
    ):
        """clock: the host's (s); None: the source's own. decoys(t) -> (k × 3) markers' (u, v, d px) where the host believes
        the plate was at t (vision/markers.py). keep: how many (Frame, Detection) pairs `log` holds, for tools.
        realtime: the reading thread takes a Mach time constraint at the source's rate (camd's ball head, #2149)."""
        self.source, self.cam, self.clock, self.stamp_lag, self.decoys = source, cam, clock, stamp_lag, decoys
        self.detector = detector or Detector(DetectorSpec(), cam.f, (cam.cx, cam.cy))
        self.queue: deque[Frame] = deque(maxlen=queue_max)
        self.lock = threading.Lock()
        self.arrived = threading.Condition(self.lock)  # notified per queued frame and at the end: `wait` sleeps on it
        self.stop_flag, self.ended = threading.Event(), threading.Event()
        self.error: BaseException | None = None
        self.log: deque[tuple[Frame, Detection | None]] = deque(maxlen=keep or 1)
        self.keep, self.probe = (
            keep,
            probe,
        )  # probe(gray, frame, grab): called on the thread per frame (ident/camlatency.py reads the LED from it)
        self.exposure_s = exposure_s  # s, asked of the camera (0: not asked: no smear is told the detector)
        self.realtime = realtime
        self.stamp = "none"
        self.anchor = Anchor()
        self.offset: float | None = None  # host clock − source clock, set at the first frame (`_anchor`)
        self.last_t = -np.inf
        self.last_cap: float | None = None
        self.last_image: np.ndarray | None = None  # the newest gray frame (a reference: tools draw on it)
        self.hist: deque[tuple[float, float, float, float]] = deque(maxlen=2)  # (t, u, v, d) of the last detections
        self.streak = 0  # of those, how many in a row followed one another (CONFIRM)
        self.said: tuple[float, float, float, float] | None = None  # (t, u, v, d) of the last one told (HOLD)
        self.spots: tuple[
            tuple[float, float, float], ...
        ] = ()  # (u, v, d px) the host proved the room's (`spot`): left out of the search
        self.misses: dict[tuple[float, float, float], int] = {}  # looks in a row a spot had no outline
        self.checked, self.turn = -np.inf, 0  # source s of the last look at a spot, and which is next
        self.n = dict(frames=0, found=0, acquire=0, track=0, dropped_queue=0, dropped_driver=0, reanchored=0)
        self.ms: deque[float] = deque(maxlen=1000)  # detection wall ms
        self.cpu_ms: deque[float] = deque(maxlen=1000)  # of those, what this thread was on a core for
        self.lat: deque[float] = deque(maxlen=1000)  # ready − t, s
        self.period: deque[float] = deque(maxlen=1000)  # spacing of the stamps, s
        self.conf: deque[float] = deque(maxlen=1000)
        self.thread = threading.Thread(target=self._run, name="vision", daemon=True)
        if autostart:
            self.start()

    # ---- the host's side (the same as plant.sensor.Sensor's) ----
    def start(self) -> None:
        if not self.thread.is_alive() and not self.ended.is_set():
            self.thread.start()

    def update(self) -> list[Frame]:
        """The frames that reached the host since the last call, oldest first; raises if the camera died."""
        if self.error is not None:
            raise RuntimeError(f"camera stopped: {self.error!r}") from self.error
        with self.lock:
            out = list(self.queue)
            self.queue.clear()
        return out

    def idle_until(self) -> tuple[float, float]:
        """(t, ready) as Sensor.idle_until: nothing is due on a clock the plant steps by (frames come on the wall's)."""
        return float("inf"), float("inf")

    def stop(self) -> None:
        self.stop_flag.set()
        self.source.close()
        if self.thread.is_alive() and threading.current_thread() is not self.thread:
            self.thread.join(2.0)

    close = stop

    def wait(self, n: int = 1, timeout: float = 5.0) -> bool:
        """Until n frames are queued, the source has ended, or `timeout` (camd's pump, tools and tests): it sleeps on `arrived`
        and wakes at each queued frame and at the end, instead of polling."""
        with self.arrived:
            self.arrived.wait_for(lambda: len(self.queue) >= n or self.ended.is_set(), timeout)
            return len(self.queue) >= n

    # ---- the thread ----
    def _now(self) -> float:
        return (self.clock or self.source.now)()

    def _run(self) -> None:
        if self.realtime:
            threadqos.realtime(float(self.source.info.get("fps") or 0.0))  # its frames feed the balance loop (#2149)
        try:
            while not self.stop_flag.is_set():
                g = self.source.read()
                if g is None:
                    break
                self._process(g)
        except Exception as e:  # noqa: BLE001 surfaced by update(): a dead camera must not read as "no ball"
            self.error = e
        finally:
            self.ended.set()
            with self.lock:
                self.arrived.notify_all()

    def spot(self, px, d_px: float) -> None:
        """An outline the host proved the room's (vision/still.py): a lamp, a ring behind the see-through plate. Left out from now on, until
        its outline is gone."""
        with self.lock:
            self.spots = (*self.spots, (float(px[0]), float(px[1]), float(d_px)))[-SPOTS:]

    def _forget_gone(self, t: float, gray: np.ndarray, decoys: np.ndarray | None) -> None:
        """One spot a CHECK_S looked at again: one with no outline for GONE looks is forgotten (the room changed, or it never was the room's)."""
        spots = self.spots
        if not spots or t - self.checked < CHECK_S:
            return
        self.checked, self.turn = t, (self.turn + 1) % len(spots)
        self.misses = {
            s: n for s, n in self.misses.items() if s in spots
        }  # (a spot pushed out by SPOTS takes its count with it)
        s = spots[self.turn]
        det = self.detector.detect(gray, s, decoys)
        if det is not None and np.hypot(det.px[0] - s[0], det.px[1] - s[1]) <= STILL_PX:
            self.misses.pop(s, None)
            return
        self.misses[s] = self.misses.get(s, 0) + 1
        if self.misses[s] >= GONE:
            del self.misses[s]
            with self.lock:
                self.spots = tuple(x for x in self.spots if x != s)

    def _prior(self, t: float) -> Sequence[float] | None:
        """Where the ball should be at t; None: search the whole picture. A ball the frame before had is looked for on its track however late this
        one comes: a search costs ten times a track, so a machine slow enough to exceed a limit once would search, exceed it again, and never leave.
        Its size is not carried on past what the next sighting may have (NEAR_D): over a long gap it has no bound, nor has the detector's work."""
        if not self.hist:
            return None
        t1, u, v, d = self.hist[-1]
        if t1 != self.last_t and t - t1 > MAX_GAP:
            return None
        if len(self.hist) == 2 and t1 > self.hist[0][0]:
            t0, u0, v0, d0 = self.hist[0]
            k = (t - t1) / (t1 - t0)
            at = (u + k * (u - u0), v + k * (v - v0), min(max(d + k * (d - d0), d / NEAR_D), d * NEAR_D))
            if self.exposure_s > 0:
                return *at, (u - u0) / (t1 - t0) * self.exposure_s, (v - v0) / (t1 - t0) * self.exposure_s
            return at
        return u, v, d

    def _anchor(self) -> None:
        """`offset` (host clock − source clock): taken at the first frame and again when the host's clock is not the
        source's steady companion. A rebuilt plant starts its time over, a different clock by more than JUMP_S: re-anchored,
        and the tracking history and the exposure order start over (counted: `reanchored`). A paused plant stands still while
        the camera runs on: re-anchored at each frame, so its first frame after is right."""
        if self.clock is None:
            self.offset = 0.0
            return
        if self.anchor.update(self.clock(), self.source.now()):
            self.n["reanchored"] += 1
            self.last_t = -np.inf
            self.hist.clear()
        self.offset = self.anchor.offset

    def _told(self, t: float, det: Detection | None, prior: Sequence[float] | None) -> Detection | None:
        """Take this frame's sighting into the track; the one to tell the host of (CONFIRM, HOLD above), or None."""
        if det is None:
            if self.hist and t - self.hist[-1][0] > MAX_GAP:
                self.hist.clear()
            return None
        here = (t, float(det.px[0]), float(det.px[1]), det.d_px)
        if prior is None or t - self.hist[-1][0] > HOLD or not _same(det, prior):
            self.streak = 0
            # A ball that rolled during a search is not where the last frame had it: the two give the line the next must lie on.
            if prior is None or not _reach(self.hist[-1], here):
                self.hist.clear()
        self.streak += 1
        self.hist.append(here)
        if self.streak < CONFIRM and not (
            self.said is not None and t - self.said[0] <= HOLD and _same(det, self.said[1:])
        ):
            return None
        self.said = here
        return det

    def _process(self, g: Grab) -> None:
        self._anchor()
        assert self.offset is not None
        driver = g.t_capture is not None
        self.stamp = "driver" if driver else "host"
        t_src = g.t_capture if g.t_capture is not None else g.t_recv
        t = t_src + self.offset - self.stamp_lag
        dt, self.last_cap = None if self.last_cap is None else t_src - self.last_cap, t_src
        t0, c0 = time.perf_counter(), time.thread_time()
        gray = self.last_image = _gray(g)
        dec = self.decoys(t) if self.decoys is not None else None
        prior = self._prior(t)
        det = self.detector.detect(gray, prior, dec, self.spots)
        took, ran = (time.perf_counter() - t0) * 1e3, (time.thread_time() - c0) * 1e3
        ready = g.t_recv + self.offset if self.source.virtual else self._now()
        t = min(
            max(t, self.last_t), ready
        )  # exposure order, and never after the arrival (host/session/host.py clamps it too)
        self.last_t = t
        told = self._told(t, det, prior)
        px, d_px, conf = (None, None, None) if told is None else (told.px, told.d_px, told.conf)
        said = {
            "lum": float(gray[::8, ::8].mean()),
            "det_ms": took,
        }  # (lum: the picture's mean, #995; det_ms: this frame's detector time, #1008)
        f = Frame(t, ready, px, NO_TRUTH, d_px=d_px, conf=conf, det=said)
        if self.probe is not None:
            self.probe(gray, f, g)
        self._forget_gone(t_src, gray, dec)
        with self.lock:  # (all of a frame at once: vision/camd_seconds.py takes the last n of each list for n frames)
            self.n["frames"] += 1
            if dt is not None:
                self.period.append(dt)
                if len(self.period) > 20 and dt > 1.5 * float(np.median(self.period)):
                    self.n["dropped_driver"] += max(int(round(dt / float(np.median(self.period)))) - 1, 1)
            self.ms.append(took)
            self.cpu_ms.append(ran)
            self.lat.append(ready - t)
            if told is not None:
                self.n["found"] += 1
                self.n[told.mode] += 1
                self.conf.append(told.conf)
            if len(self.queue) == self.queue.maxlen:
                self.n["dropped_queue"] += 1
            self.queue.append(f)
            self.arrived.notify_all()
            if self.keep:
                self.log.append((f, told))

    def report(self) -> dict:
        """Counts and the timing of what has run: frames, found, dropped (driver stamps / full queue), detection ms, ready − t."""

        def q(x, p):
            return float(np.percentile(x, p)) if x else float("nan")

        with self.lock:
            n, ms, lat, conf, period = dict(self.n), list(self.ms), list(self.lat), list(self.conf), list(self.period)
        per = float(np.median(period)) if period else float("nan")
        return {
            **n,
            "stamp": self.stamp,
            "fps": 1 / per if per == per and per > 0 else float("nan"),
            "detect_ms": {"mean": float(np.mean(ms)) if ms else float("nan"), "p95": q(ms, 95), "max": q(ms, 100)},
            "ready_minus_t_ms": {"mean": 1e3 * float(np.mean(lat)) if lat else float("nan"), "p95": 1e3 * q(lat, 95)},
            "conf_mean": float(np.mean(conf)) if conf else float("nan"),
            "stamp_lag_s": self.stamp_lag,
            "source": self.source.info,
        }
