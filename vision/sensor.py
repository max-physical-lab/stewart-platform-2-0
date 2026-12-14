"""The real camera as the host's `Sensor`: frames out of a thread, as `hw.camera.Frame`.

`VisionSensor` reads a `Source` (vision/source.py: USB or a video) on its own thread, runs the `Detector` on each
frame, and queues `Frame(t, ready, px, truth, d_px=…)` in the units plant/sensor.py documents: `t` the exposure
(host clock, s), `ready` when the host has it (after detection), `px` the ball center's pixel (the model's convention,
None: not seen or below the confidence floor), `d_px` the apparent diameter. `truth` is NaN (the real machine has no truth)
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
from typing import Callable

import cv2
import numpy as np

from hw.camera import Camera
from hw.camera import Frame

from .clockmap import Anchor
from .detect import STILL_PX, Detection, Detector, DetectorSpec
from .source import Grab, Source

NO_TRUTH = np.full(2, np.nan)  # Frame.truth: the real machine has none
MAX_GAP = 0.06  # s: a ball last seen longer ago than this is searched for, not tracked
SPOTS = 16  # the room's outlines kept, the newest
CHECK_S = 1.0  # s between looks at one spot: is its outline still there
GONE = 3  # looks without it: the spot is forgotten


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
    ):
        """clock: the host's (s); None: the source's own. decoys(t) -> (k × 3) markers' (u, v, d px) where the host believes
        the plate was at t (vision/markers.py). keep: how many (Frame, Detection) pairs `log` holds, for tools."""
        self.source, self.cam, self.clock, self.stamp_lag, self.decoys = source, cam, clock, stamp_lag, decoys
        self.detector = detector or Detector(DetectorSpec(), cam.f, (cam.cx, cam.cy))
        self.queue: deque[Frame] = deque(maxlen=queue_max)
        self.lock = threading.Lock()
        self.arrived = threading.Condition(self.lock)  # notified per queued frame and at the end: `wait` sleeps on it
        self.stop_flag, self.ended = threading.Event(), threading.Event()
        self.error: BaseException | None = None
        self.log: deque[tuple[Frame, Detection | None]] = deque(maxlen=keep or 1)
        self.keep, self.probe = keep, probe  # probe(gray, frame, grab): called on the thread per frame (ident/camlatency.py reads the LED from it)
        self.stamp = "none"
        self.anchor = Anchor()
        self.offset: float | None = None  # host clock − source clock, set at the first frame (`_anchor`)
        self.last_t = -np.inf
        self.last_cap: float | None = None
        self.last_image: np.ndarray | None = None  # the newest gray frame (a reference: tools draw on it)
        self.hist: deque[tuple[float, float, float, float]] = deque(maxlen=2)  # (t, u, v, d) of the last detections
        self.spots: tuple[tuple[float, float, float], ...] = ()  # (u, v, d px) the host proved the room's (`spot`): left out of the search
        self.misses: dict[tuple[float, float, float], int] = {}  # looks in a row a spot had no outline
        self.checked, self.turn = -np.inf, 0  # source s of the last look at a spot, and which is next
        self.n = dict(frames=0, found=0, acquire=0, track=0, dropped_queue=0, dropped_driver=0, reanchored=0)
        self.ms: deque[float] = deque(maxlen=1000)  # detection wall ms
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
        self.misses = {s: n for s, n in self.misses.items() if s in spots}  # (a spot pushed out by SPOTS takes its count with it)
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

    def _prior(self, t: float) -> tuple[float, float, float] | None:
        if not self.hist or t - self.hist[-1][0] > MAX_GAP:
            return None
        t1, u, v, d = self.hist[-1]
        if len(self.hist) == 2 and t1 > self.hist[0][0]:
            t0, u0, v0, d0 = self.hist[0]
            k = (t - t1) / (t1 - t0)
            return u + k * (u - u0), v + k * (v - v0), max(d + k * (d - d0), 1.0)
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

    def _process(self, g: Grab) -> None:
        self._anchor()
        assert self.offset is not None
        driver = g.t_capture is not None
        self.stamp = "driver" if driver else "host"
        t_src = g.t_capture if g.t_capture is not None else g.t_recv
        t = t_src + self.offset - self.stamp_lag
        if self.last_cap is not None:
            dt = t_src - self.last_cap
            with self.lock:  # (every statistic is written under the lock `report` reads them under)
                self.period.append(dt)
                if len(self.period) > 20 and dt > 1.5 * float(np.median(self.period)):
                    self.n["dropped_driver"] += max(int(round(dt / float(np.median(self.period)))) - 1, 1)
        self.last_cap = t_src
        t0 = time.perf_counter()
        gray = self.last_image = _gray(g)
        dec = self.decoys(t) if self.decoys is not None else None
        det = self.detector.detect(gray, self._prior(t), dec, self.spots)
        with self.lock:
            self.ms.append((time.perf_counter() - t0) * 1e3)
        ready = g.t_recv + self.offset if self.source.virtual else self._now()
        t = min(max(t, self.last_t), ready)  # exposure order, and never after the arrival (host/session/host.py clamps it too)
        self.last_t = t
        px, d_px, conf = (None, None, None) if det is None else (det.px, det.d_px, det.conf)
        f = Frame(t, ready, px, NO_TRUTH, d_px=d_px, conf=conf)
        if self.probe is not None:
            self.probe(gray, f, g)
        if det is not None:
            self.hist.append((t, float(det.px[0]), float(det.px[1]), det.d_px))
        elif self.hist and t - self.hist[-1][0] > MAX_GAP:
            self.hist.clear()
        self._forget_gone(t_src, gray, dec)
        with self.lock:
            self.n["frames"] += 1
            self.lat.append(ready - t)
            if det is not None:
                self.n["found"] += 1
                self.n[det.mode] += 1
                self.conf.append(det.conf)
            if len(self.queue) == self.queue.maxlen:
                self.n["dropped_queue"] += 1
            self.queue.append(f)
            self.arrived.notify_all()
            if self.keep:
                self.log.append((f, det))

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
