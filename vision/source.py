"""Where frames come from: a USB (UVC) camera through OpenCV, or a recorded video, behind one interface.

A `Source.read()` blocks for the next frame and returns a `Grab`: the image, when it reached us (`t_recv`, the source's
clock, taken once the decoded buffer is in hand; on a camera's own even beat once `beat` is set, hw/beat.py) and, if the driver stamps its buffers, when
it was captured (`t_capture`, mapped onto the source's clock). Which one a Frame is stamped from is recorded
(`stamp`: "driver" | "host"): V4L2 gives a usable buffer stamp, AVFoundation and DirectShow mostly zero (then the host
receive time stands in). Neither is the exposure: the difference
is the **stamp lag** that `ident.camlatency` measures (the H7 number is the whole exposure → host delay, bringup.md §4).

`UsbSource` sets everything explicitly (pixel format, resolution, fps, one buffer, manual exposure when asked) and reads
back what the driver agreed to: a camera that answers 640×480 to a 1280×960 request is an error, not a quiet fallback.
`VideoSource` plays a file with the file's own clock (`virtual`: its frames arrive at index/fps, as fast as the consumer
takes them, deterministic) or paced to a clock (`pace=`), the interface the live camera has.
"""

from __future__ import annotations

import sys
import threading
import time
from collections import deque
from dataclasses import dataclass
from typing import Callable

import cv2
import numpy as np

from hw.beat import Beat


class CameraError(RuntimeError):
    pass


Want = Callable[[], bool]  # asked once a frame is in hand: True means its image is decoded (see `Source.read`)


def always() -> bool:
    return True


@dataclass
class Grab:
    image: np.ndarray | None  # (h, w) gray or (h, w, 3) BGR, uint8; None: not decoded (the `want` of `read` said no)
    t_recv: float  # source clock, s: the driver handed the buffer over
    t_capture: float | None  # source clock, s: the driver's capture stamp mapped onto it; None: the driver gave none
    index: int  # frames since open (a gap in the driver's own counter is a dropped frame)


class StampMap:
    """Driver buffer stamps (their own clock) onto the host's: stamp + offset, the offset the running minimum of
    (receive − stamp) over `window` frames, so a mapped stamp is never after its frame's arrival and USB jitter does
    not enter it. What stays is the quickest frame's transfer delay (unknown: part of the stamp lag)."""

    def __init__(self, window: int = 300):
        self.seen: deque[float] = deque(maxlen=window)

    def __call__(self, stamp: float, t_recv: float) -> float:
        self.seen.append(t_recv - stamp)
        return stamp + min(self.seen)


class Source:
    virtual = False  # frames arrive on the file's clock, not the wall's (`ready` is then t_recv)
    info: dict

    def now(self) -> float:
        return time.monotonic()

    def read(self, want: Want = always) -> Grab | None:
        """The next frame, blocking; None: the source is closed or ended. `want()` is asked once the frame is in hand: when it says no
        the frame is not decoded (`image` None), so a consumer that needs only some frames pays only for those (#491)."""
        raise NotImplementedError

    def close(self) -> None:
        pass


MAX_BAD = 5  # grabs or decodes failing in a row before a live camera counts as dead
CLOSE_WAIT_S = 3.0  # how long close() waits for a read in flight
FOURCC_OK = {"MJPG", "YUY2", "GREY", "Y800", "YUYV", "UYVY", "NV12"}


def _fourcc(code: str) -> int:
    return cv2.VideoWriter.fourcc(*code)


def _unfourcc(v: float) -> str:
    return "".join(chr((int(v) >> 8 * i) & 0xFF) for i in range(4))


class UsbSource(Source):
    def __init__(
        self,
        index: int = 0,
        width: int = 1280,
        height: int = 960,
        fps: float = 120.0,
        fourcc: str = "MJPG",
        exposure_ms: float | None = None,
        clock: Callable[[], float] = time.monotonic,
    ):
        if fourcc not in FOURCC_OK:
            raise CameraError(f"fourcc {fourcc!r}: one of {sorted(FOURCC_OK)}")
        self.clock, self.index, self.closed, self.lock = clock, 0, False, threading.Lock()
        self.cap = cv2.VideoCapture(index)
        if not self.cap.isOpened():
            raise CameraError(f"camera {index} did not open (in use, no permission, or not there)")
        c = self.cap
        c.set(cv2.CAP_PROP_FOURCC, _fourcc(fourcc))  # before the size: the driver picks a mode from the pair
        c.set(cv2.CAP_PROP_FRAME_WIDTH, width)
        c.set(cv2.CAP_PROP_FRAME_HEIGHT, height)
        c.set(cv2.CAP_PROP_FPS, fps)
        c.set(
            cv2.CAP_PROP_BUFFERSIZE, 1
        )  # the driver's queue: one frame, so a slow consumer sees the newest, not a backlog
        if exposure_ms is not None:  # best effort, backend-specific: read back and recorded, never assumed
            if sys.platform.startswith("linux"):
                c.set(cv2.CAP_PROP_AUTO_EXPOSURE, 1)  # V4L2: 1 = manual
                c.set(cv2.CAP_PROP_EXPOSURE, exposure_ms * 10)  # V4L2: units of 100 µs
            else:
                c.set(cv2.CAP_PROP_AUTO_EXPOSURE, 0.25)
                c.set(cv2.CAP_PROP_EXPOSURE, exposure_ms)
        got = (int(c.get(cv2.CAP_PROP_FRAME_WIDTH)), int(c.get(cv2.CAP_PROP_FRAME_HEIGHT)))
        self.info = {
            "source": f"usb:{index}",
            "requested": {"size": (width, height), "fps": fps, "fourcc": fourcc},
            "size": got,
            "fps": float(c.get(cv2.CAP_PROP_FPS)),
            "fourcc": _unfourcc(c.get(cv2.CAP_PROP_FOURCC)),
            "exposure": float(c.get(cv2.CAP_PROP_EXPOSURE)),
            "auto_exposure": float(c.get(cv2.CAP_PROP_AUTO_EXPOSURE)),
            "exposure_asked_ms": exposure_ms,
        }
        if got != (width, height):
            c.release()
            raise CameraError(
                f"camera {index} gave {got[0]}x{got[1]} for {width}x{height} {fourcc} (the mode is not offered)"
            )
        self.stamps, self.last_stamp, self.bad = StampMap(), None, 0
        self.beat: Beat | None = (
            None  # set once the stream runs evenly (vision/uvc.py `open_source`): from then on `t_recv` is even
        )

    def now(self) -> float:
        return self.clock()

    def read(self, want: Want = always) -> Grab | None:
        """The next frame, blocking; None: closed. A camera that stops delivering (unplugged, the driver gave up: `MAX_BAD`
        grabs or decodes in a row fail) is a `CameraError`, which `VisionSensor.update` raises: not a ball never seen. The JPEG
        decode (`retrieve`, 2–4 ms at 1280×960) runs only when `want()` says so; `want` is asked with the source lock held, so it
        reads state and nothing that takes that lock."""
        while True:
            with self.lock:  # close() waits for a read in flight: releasing the device under it is a segfault
                if self.closed:
                    return None
                ok = self.cap.grab()
                wanted = ok and want()
                img = self.cap.retrieve()[1] if wanted else None
                t = self.clock()
                ms = self.cap.get(cv2.CAP_PROP_POS_MSEC)
            if ok and (not wanted or img is not None):
                break
            self.bad += 1
            if self.bad >= MAX_BAD and not self.closed:
                raise CameraError(
                    f"camera {self.info['source']}: {self.bad} frames in a row not delivered (unplugged, or the driver gave up)"
                )
        self.bad = 0
        self.index += 1
        return Grab(img, t if self.beat is None else self.beat(t), self._captured(ms, t), self.index - 1)

    def _captured(self, ms: float, t_recv: float) -> float | None:
        """The driver's stamp of a frame on the host's clock; None: it gave none, or not a later one than the last."""
        stamp = ms / 1e3
        if stamp <= (self.last_stamp or 0.0):
            return None
        self.last_stamp = stamp
        return self.stamps(stamp, t_recv)

    def close(self) -> None:
        self.closed = True
        if self.lock.acquire(
            timeout=CLOSE_WAIT_S
        ):  # a read stuck in the driver: the device is left to it, not waited on for ever
            try:
                self.cap.release()
            finally:
                self.lock.release()


def packets(path: str, lo: int, hi: int) -> list[np.ndarray]:
    """Frames lo..hi of a recording as stored: an MJPG video's packets, not decoded."""
    cap = cv2.VideoCapture(path, cv2.CAP_FFMPEG, [cv2.CAP_PROP_FORMAT, -1])
    out = []
    for i in range(hi):
        ok, packet = cap.read()
        if not ok:
            break
        if i >= lo:
            out.append(packet.ravel().copy())
    cap.release()
    return out


class VideoSource(Source):
    def __init__(
        self,
        path: str,
        fps: float | None = None,
        latency: float = 0.020,
        pace: str = "virtual",
        clock: Callable[[], float] | None = None,
        t0: float | None = None,
        loop: bool = False,
    ):
        """`pace`: "virtual" frames come as fast as taken, stamped index/fps from `t0` (0), arriving `latency` later;
        "clock" each waits for `clock()` ≥ its time (a sim's clock, or wall time by default), `t0` (the clock's value
        at the first read) the first frame's."""
        if pace not in ("virtual", "clock"):
            raise CameraError(f"pace {pace!r}: virtual | clock")
        self.cap = cv2.VideoCapture(path)
        if not self.cap.isOpened():
            raise CameraError(f"video {path!r} did not open")
        self.fps = fps or float(self.cap.get(cv2.CAP_PROP_FPS)) or 120.0
        self.latency, self.t0, self.loop, self.pace = latency, t0, loop, pace
        self.virtual = pace == "virtual"
        self.clock = clock or time.monotonic
        if self.virtual and self.t0 is None:
            self.t0 = 0.0
        self.index, self.closed, self.lock, self.last = (
            0,
            False,
            threading.Lock(),
            None,
        )  # last: the clock at the previous poll
        self.info = {
            "source": f"video:{path}",
            "size": (int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH)), int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))),
            "fps": self.fps,
            "frames": int(self.cap.get(cv2.CAP_PROP_FRAME_COUNT)),
            "pace": pace,
        }

    def now(self) -> float:
        return self.clock()

    def read(self, want: Want = always) -> Grab | None:
        with self.lock:
            if self.closed:
                return None
            ok = self.cap.grab()
            if not ok and self.loop:
                self.cap.set(cv2.CAP_PROP_POS_FRAMES, 0)
                ok = self.cap.grab()
            wanted = ok and want()
            img = self.cap.retrieve()[1] if wanted else None
        if not ok or (wanted and img is None):
            return None
        if self.t0 is None:
            self.t0 = self.clock()
        if not self.virtual:
            while not self.closed:
                now = self.clock()
                if (
                    self.last is not None and now < self.last
                ):  # the clock started over (a rebuilt plant): the file's timeline moves with it
                    self.t0 += now - self.last
                self.last = now
                if now >= self.t0 + self.index / self.fps + self.latency:
                    break
                time.sleep(2e-4)
        tc = self.t0 + self.index / self.fps
        self.index += 1
        return Grab(img, tc + self.latency, tc, self.index - 1)

    def close(self) -> None:
        self.closed = True
        with self.lock:
            self.cap.release()
