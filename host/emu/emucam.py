"""The emulator's camera as the host's sensor (host/emu/camwire.py writes it): rows off a pipe, as `hw.camera.Frame`.

The same surface as vision/sensor.py VisionSensor (update, idle_until, error, cam, stop/close), so whatever wraps the real
camera wraps this one unchanged. A row's times are the emulator's plant clock, which is the emulated G474's (the emulator
feeds the firmware the plant's time: host/emu/emulator.py serve, app.rx(w.p.t, …)); the host's are G474 − theta
(host/clock/model.py: theta = G474 time − host time), so t_host = t_plant − theta(), and `ready` is clamped to the host's now
(a frame cannot reach the host before the host's clock says it is there). A closed pipe is an error at the next update(),
not a ball that is never seen; the queue is bounded (the oldest dropped, counted), never blocking the reader.
"""

from __future__ import annotations

import logging
import math
import os
import select
import threading
from collections import deque
from collections.abc import Callable

from hwc.ops import jsonlog
import numpy as np

from hw.camera import Frame
from host.emu.camwire import ROW, TRUTH
from host.base.stopthread import join as join_thread

NO_TRUTH = np.full(2, np.nan)
QUEUE = 64  # frames: half a second at 120 fps


class EmuCam:
    def __init__(
        self,
        fd: int,
        cam,
        theta: Callable[[], float],
        now: Callable[[], float],
        truth: bool = False,
        autostart: bool = True,
    ):
        """fd: the pipe's read end; cam: hw.camera.Camera (the host's model of the camera); theta(): G474 − host s;
        now(): the host's clock; truth: rows carry the ball's true x, y (the emulator ran with --camera-truth)."""
        self.fd = fd
        self.cam = cam
        self.theta = theta
        self.now = now
        self.truth = truth
        self.row = TRUTH if truth else ROW
        self.queue: deque[Frame] = deque(maxlen=QUEUE)
        self.lock = threading.Lock()
        self.error: BaseException | None = None
        self.stats = {"rows": 0, "dropped": 0}
        self.lat: deque[float] = deque(maxlen=1000)  # ready − t, s (host clock, before clamping)
        self.stop_flag = threading.Event()
        self.wake_r, self.wake_w = (
            os.pipe()
        )  # stop() writes here: the reader's select returns, so a reader waiting on a quiet pipe ends
        self._fds_closed = False
        self.thread = threading.Thread(target=self._run, name="emucam", daemon=True)
        if autostart:
            self.thread.start()

    # ---- the host's side (plant.sensor.Sensor's and VisionSensor's) ----
    def update(self) -> list[Frame]:
        """The frames in since the last call; once they are taken, a dead pipe raises (frames it sent are not lost)."""
        with self.lock:
            out = list(self.queue)
            self.queue.clear()
        if not out and self.error is not None:
            raise RuntimeError(f"camera stopped: {self.error!r}") from self.error
        return out

    def idle_until(self) -> tuple[float, float]:
        return math.inf, math.inf  # (frames come on their own thread, as the real camera's)

    def stop(self) -> None:
        self.stop_flag.set()
        if self._fds_closed:
            return
        os.write(self.wake_w, b"x")
        if not join_thread(self.thread, "emulator camera"):
            return  # the reader still holds the fds: they stay open (a later stop tries again)
        for fd in (self.fd, self.wake_r, self.wake_w):
            try:
                os.close(fd)
            except OSError:
                pass
        self._fds_closed = True

    close = stop

    def report(self) -> dict:
        lat = np.asarray(self.lat, float) if self.lat else np.zeros(0)
        return {"source": "emu", **self.stats, "latency_ms_median": float(np.median(lat)) * 1e3 if lat.size else None}

    # ---- the thread ----
    def frame(self, row: bytes) -> Frame:
        vals = self.row.unpack(row)
        t, ready, u, v, d = vals[:5]
        theta, now = self.theta(), self.now()
        t_h, ready_h = t - theta, ready - theta
        self.lat.append(ready_h - t_h)
        px = None if math.isnan(u) else np.array([u, v])
        truth = np.array(vals[5:7]) if self.truth else NO_TRUTH
        return Frame(t_h, min(ready_h, now), px, truth, d_px=None if math.isnan(d) else d)

    def _run(self) -> None:
        buf, size = b"", self.row.size
        try:
            while not self.stop_flag.is_set():
                ready, _, _ = select.select([self.fd, self.wake_r], [], [])
                if self.wake_r in ready:  # stop(): the loop condition ends it
                    continue
                data = os.read(self.fd, 4096)
                if not data:
                    raise EOFError("the emulator's camera pipe closed")
                buf += data
                n = len(buf) // size
                frames = [self.frame(buf[i * size : (i + 1) * size]) for i in range(n)]
                buf = buf[n * size :]
                with self.lock:
                    over = len(self.queue) + len(frames) - QUEUE
                    self.stats["dropped"] += max(0, over)
                    self.queue.extend(frames)
                self.stats["rows"] += n
        except Exception as e:  # noqa: BLE001 surfaced by update(): a dead camera must not read as "no ball"
            if not self.stop_flag.is_set():
                self.error = e
            else:
                jsonlog.event(
                    logging.getLogger(__name__),
                    logging.WARNING,
                    "reader_ended",
                    f"emucam: reader ended while stopping ({type(e).__name__}: {e})",
                )
