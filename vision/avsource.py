"""The USB camera on macOS through our own AVFoundation session, behind the same `Source` interface as `UsbSource`
(vision/source.py): a `read()` blocks for the next frame and returns a `Grab`.

OpenCV's AVFoundation backend takes frames on a dispatch queue it makes with no QoS class (`dispatch_queue_create("cameraQueue",
DISPATCH_QUEUE_SERIAL)` in cap_avfoundation_mac.mm), so that queue runs at the default priority (31) and a frame waits there behind
other programs' work (#2149). Here the queue is made with `dispatch_queue_attr_make_with_qos_class` at user-interactive, and the priority
it really runs at is read back in the first frame's callback (recorded in `info["queue_priority"]`, said in the log: a class that was
asked for says nothing, core/threadqos.py). The frames arrive as 32BGRA pixel buffers, as OpenCV asks for them: macOS decodes the
camera's MJPEG either way, and the copy to an image runs only when `read`'s `want` says yes (`UsbSource`'s lazy decode, kept). One
frame is kept, the newest, as with a one-buffer driver, and it is retained past its callback (`CMSampleBufferGetImageBuffer`'s caller
does not own the buffer, CoreMedia's CMSampleBuffer.h) beside the one a read is decoding at most: the slot is emptied when a read
takes it, and a superseded or consumed buffer is released at once, so the output's pool never waits on more than two.

The camera's own promises are `UsbSource`'s: the mode is set explicitly and read back (a size it does not give is an error), a camera
that dies or stops delivering is a `CameraError`, `close()` during a read returns None, and `t_recv` is when the frame reached this
process (its callback), evened by `beat` once set. No driver capture stamp is mapped (`t_capture` is None, as AVFoundation's mostly
are). The backend (`begin`/`stop`, a callback per frame) is the seam tests push frames through; the AVFoundation one loads here only
on macOS, so this module imports anywhere.
"""

from __future__ import annotations

import ctypes
import importlib
import logging
import sys
import threading
import time
from collections.abc import Callable
from typing import Any, Protocol

import numpy as np

from core import threadqos
from hwc.ops.jsonlog import event
from hwc.serve.qos import USER_INTERACTIVE

from hw.beat import Beat

from .source import FOURCC_OK, MAX_BAD, CameraError, Grab, Source, Want, always

_LOG = logging.getLogger("vision.camd")  # (the daemon's log name, as in vision/uvc.py)
STALL_S = 1.0  # s without a frame before a read counts it bad; MAX_BAD in a row is a dead camera (`UsbSource`'s rule)
Push = Callable[..., None]  # (frame, t_recv, queue_class|None, queue_priority|None)
Died = Callable[[str], None]


class _Backend(Protocol):
    """One camera session: `begin` opens it at the size and rate asked and returns what the camera agreed to
    ({size, fps, fourcc}); `push` is called per frame on the capture queue, `died` when the session ends badly."""

    def begin(self, index: int, width: int, height: int, fps: float, fourcc: str, push: Push, died: Died) -> dict: ...

    def stop(self) -> None: ...


class AvSource(Source):
    def __init__(
        self,
        index: int = 0,
        width: int = 1280,
        height: int = 960,
        fps: float = 120.0,
        fourcc: str = "MJPG",
        exposure_ms: float | None = None,
        clock: Callable[[], float] = time.monotonic,
        backend: _Backend | None = None,
        decode: Callable[[Any], np.ndarray] | None = None,
    ):
        if fourcc not in FOURCC_OK:
            raise CameraError(f"fourcc {fourcc!r}: one of {sorted(FOURCC_OK)}")
        self.clock, self.index, self.bad = clock, 0, 0
        self._cv = threading.Condition()
        self._frame: Any = None
        self._t, self._seq, self._taken = 0.0, 0, 0
        self._closed, self._died = False, None
        self._decode = decode or _decode_pixel_buffer
        self._backend = backend or _AvBackend(clock)
        self.info: dict[str, Any] = {
            "source": f"usb:{index}",
            "queue_priority": None,
        }  # (the callback reads it: before `begin`)
        got = self._backend.begin(index, width, height, fps, fourcc, self._push, self._die)
        if tuple(got["size"]) != (width, height):
            self._backend.stop()
            raise CameraError(
                f"camera {index} gave {got['size'][0]}x{got['size'][1]} for {width}x{height} {fourcc} (the mode is not offered)"
            )
        self.info.update(
            requested={"size": (width, height), "fps": fps, "fourcc": fourcc},
            size=tuple(got["size"]),
            fps=float(got["fps"]),
            fourcc=got["fourcc"],
            exposure=0.0,  # (not read through AVFoundation: camd sets it through uvc-util, vision/uvc.py)
            auto_exposure=0.0,
            exposure_asked_ms=exposure_ms,
        )
        self.beat: Beat | None = None

    def now(self) -> float:
        return self.clock()

    def _push(self, frame: Any, t: float, queue_class: int | None = None, queue_priority: int | None = None) -> None:
        noted = False
        with self._cv:
            if self._closed or self._died is not None:
                _drop(frame)  # (retained past its callback: released here, never held by a closed or dead source)
                return
            old, self._frame, self._t, self._seq = self._frame, frame, t, self._seq + 1
            _drop(old)  # (superseded before any read took it: its pool memory is free for the next frame)
            if queue_priority is not None and self.info["queue_priority"] is None:
                self.info["queue_priority"] = queue_priority
                noted = True
            self._cv.notify_all()
        if noted:  # (outside the lock: the log writes)
            level = logging.INFO if (queue_priority or 0) >= 46 else logging.WARNING
            what = (
                f"capture queue class {queue_class:#x}, priority {queue_priority}"
                if queue_class is not None
                else f"priority {queue_priority}"
            )
            if level == logging.WARNING:
                what += ": frames wait there behind other programs' work"
            event(_LOG, level, "camera_queue", what)

    def _die(self, why: str) -> None:
        with self._cv:
            if self._died is None:
                self._died = why
            _drop(self._frame)  # (a dead source holds nothing retained)
            self._frame = None
            self._cv.notify_all()

    def read(self, want: Want = always) -> Grab | None:
        """The next frame, blocking; None: closed. A camera that stops delivering (`MAX_BAD` stalls in a row) or whose session
        ends badly is a `CameraError`. `want()` is asked once a frame is in hand; only then is its image decoded."""
        while True:
            with self._cv:
                while self._seq == self._taken and not self._closed and self._died is None:
                    if not self._cv.wait(STALL_S):
                        self.bad += 1
                        if self.bad >= MAX_BAD:
                            raise CameraError(
                                f"camera {self.info['source']}: {self.bad} frames in a row not delivered (unplugged, or the driver gave up)"
                            )
                if self._died is not None:
                    raise CameraError(self._died)
                if self._seq == self._taken:
                    return None  # closed, and nothing newer than the last read
                frame, t, self._taken = self._frame, self._t, self._seq
                self._frame = None  # (the slot empties: this read alone holds the buffer until it is released below)
            img = None
            wanted = want()
            if wanted:
                try:
                    img = self._decode(frame)
                except Exception:  # noqa: BLE001 a frame that cannot be read counts bad, as an undelivered one does
                    img = None
            _drop(
                frame
            )  # (consumed or unreadable: released before the next wait, never held beside the slot's next frame)
            if wanted and img is None:
                self.bad += 1
                if self.bad >= MAX_BAD:
                    raise CameraError(f"camera {self.info['source']}: {self.bad} frames in a row not delivered")
                continue
            self.bad = 0
            self.index += 1
            return Grab(img, t if self.beat is None else self.beat(t), None, self.index - 1)

    def close(self) -> None:
        with self._cv:
            self._closed = True
            _drop(self._frame)  # (the held frame follows the source: released, not left for the collector)
            self._frame = None
            self._cv.notify_all()
        self._backend.stop()


class _Held:
    """A pixel buffer retained past its callback (`CMSampleBufferGetImageBuffer`'s caller does not own it, CoreMedia's
    CMSampleBuffer.h): `release` CFReleases it exactly once, when AvSource drops it."""

    __slots__ = ("_done", "_release", "pb")

    def __init__(self, pb: Any, release: Callable[[Any], None]) -> None:
        self.pb, self._release, self._done = pb, release, False

    def release(self) -> None:
        if not self._done:
            self._done = True
            self._release(self.pb)


def _drop(frame: Any) -> None:
    if isinstance(frame, _Held):
        frame.release()


def _decode_pixel_buffer(pb: Any) -> np.ndarray:
    """A 32BGRA pixel buffer as a BGR image (h, w, 3) uint8 — what OpenCV's retrieve returns for the same buffers."""
    Quartz = _framework("Quartz")
    pb = pb.pb if isinstance(pb, _Held) else pb

    Quartz.CVPixelBufferLockBaseAddress(pb, Quartz.kCVPixelBufferLock_ReadOnly)
    try:
        h, w, row = (
            Quartz.CVPixelBufferGetHeight(pb),
            Quartz.CVPixelBufferGetWidth(pb),
            Quartz.CVPixelBufferGetBytesPerRow(pb),
        )
        addr = int(Quartz.CVPixelBufferGetBaseAddress(pb))
        if not addr:
            raise RuntimeError("pixel buffer without a base address")
        bgra = np.ctypeslib.as_array((ctypes.c_ubyte * (row * h)).from_address(addr)).reshape(h, row)[:, : w * 4]
        return bgra.reshape(h, w, 4)[:, :, :3].copy()
    finally:
        Quartz.CVPixelBufferUnlockBaseAddress(pb, Quartz.kCVPixelBufferLock_ReadOnly)


def _framework(name: str) -> Any:
    """A PyObjC framework module, loaded on use: this module imports anywhere, and they exist only on macOS."""
    return importlib.import_module(name)


JPEG_SUBTYPE = 0x6A706567  # 'jpeg': the subtype of the camera's MJPEG formats


def _dims(desc: Any) -> tuple[int, int]:
    CoreMedia = _framework("CoreMedia")

    d = CoreMedia.CMVideoFormatDescriptionGetDimensions(desc)
    return (int(d.width), int(d.height)) if hasattr(d, "width") else (int(d[0]), int(d[1]))


def _fourcc_name(subtype: int) -> str:
    return "MJPG" if subtype == JPEG_SUBTYPE else "".join(chr((subtype >> shift) & 0xFF) for shift in (24, 16, 8, 0))


def _capture_queue() -> Any:
    """A serial dispatch queue at user-interactive: the class OpenCV's camera queue does not name (cap_avfoundation_mac.mm).
    PyObjC's libdispatch bindings type the setter's queue argument as an OS_dispatch_queue object (the runtime's method
    encoding is @"NSObject<OS_dispatch_queue>"), so the queue is made through them, not as a bare pointer."""
    dispatch = _framework("dispatch")

    attr = dispatch.dispatch_queue_attr_make_with_qos_class(None, USER_INTERACTIVE, 0)
    queue = dispatch.dispatch_queue_create(b"sp2.camera", attr)
    if queue is None:
        raise CameraError("the capture queue could not be made (dispatch_queue_create)")
    return queue


def _queue_readback() -> tuple[int, int | None]:
    """The calling (capture queue) thread's QoS class and the priority macOS schedules it at."""
    lib = ctypes.CDLL("/usr/lib/libSystem.dylib")
    cls = ctypes.c_int()
    lib.pthread_get_qos_class_np(ctypes.c_void_p(threading.get_ident()), ctypes.byref(cls), None)
    return cls.value, threadqos.priority()


class _AvBackend:
    """AVFoundation through PyObjC. Loaded only when begun (so the module imports on any system); the session's frames land on
    our QoS queue, and its runtime errors come back through `died`."""

    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self._clock = clock
        self._session = self._delegate = self._out = self._queue = None

    def begin(self, index: int, width: int, height: int, fps: float, fourcc: str, push: Push, died: Died) -> dict:
        if sys.platform != "darwin":
            raise CameraError("AVFoundation capture is macOS only (SP2_CAMERA_BACKEND=opencv uses OpenCV instead)")
        AVF = _framework("AVFoundation")
        CM = _framework("CoreMedia")
        Foundation = _framework("Foundation")
        Quartz = _framework("Quartz")

        inp, fmt, subtype, got_fps = self._device(index, width, height, fps, fourcc)
        noted = []

        def on_frame(sample: Any) -> None:
            pb = CM.CMSampleBufferGetImageBuffer(sample)
            if pb is None:
                return
            Foundation.CFRetain(pb)  # (not ours to keep: retained until AvSource drops it, _Held)
            held = _Held(pb, Foundation.CFRelease)
            if not noted:  # (the first frame says what the queue really runs at)
                noted.append(True)
                cls, prio = _queue_readback()
                push(held, self._clock(), cls, prio)
            else:
                push(held, self._clock())

        delegate = _delegate_class().alloc().init()
        delegate._on_frame = on_frame
        delegate._on_error = lambda note: died(f"camera usb:{index}: the capture session ended ({note.userInfo()})")
        session = AVF.AVCaptureSession.alloc().init()
        session.setSessionPreset_(AVF.AVCaptureSessionPresetInputPriority)
        if not session.canAddInput_(inp):
            raise CameraError(f"camera {index} did not open (in use, no permission, or not there)")
        session.addInput_(inp)
        out = AVF.AVCaptureVideoDataOutput.alloc().init()
        out.setVideoSettings_(
            {
                str(Quartz.kCVPixelBufferWidthKey): width,
                str(Quartz.kCVPixelBufferHeightKey): height,
                str(Quartz.kCVPixelBufferPixelFormatTypeKey): Quartz.kCVPixelFormatType_32BGRA,
            }
        )
        out.setAlwaysDiscardsLateVideoFrames_(True)
        if not session.canAddOutput_(out):
            raise CameraError(f"camera {index} did not open (in use, no permission, or not there)")
        session.addOutput_(out)
        self._queue = _capture_queue()
        out.setSampleBufferDelegate_queue_(delegate, self._queue)
        Foundation.NSNotificationCenter.defaultCenter().addObserver_selector_name_object_(
            delegate, "sessionError:", AVF.AVCaptureSessionRuntimeErrorNotification, session
        )
        self._session, self._delegate, self._out = session, delegate, out
        session.startRunning()
        if not session.isRunning():
            self.stop()
            raise CameraError(f"camera {index} did not open (in use, no permission, or not there)")
        return {"size": _dims(fmt.formatDescription()), "fps": got_fps, "fourcc": _fourcc_name(subtype)}

    def _device(self, index: int, width: int, height: int, fps: float, fourcc: str) -> tuple[Any, Any, int, float]:
        """The `index`-th video device configured at the size and rate asked, and its input: (input, format, subtype, fps read back)."""
        AVF = _framework("AVFoundation")
        CM = _framework("CoreMedia")

        types = [AVF.AVCaptureDeviceTypeExternal, AVF.AVCaptureDeviceTypeBuiltInWideAngleCamera]
        found = AVF.AVCaptureDeviceDiscoverySession.discoverySessionWithDeviceTypes_mediaType_position_(
            types, AVF.AVMediaTypeVideo, AVF.AVCaptureDevicePositionUnspecified
        )
        devices = list(found.devices())
        if index >= len(devices):
            raise CameraError(f"camera {index} did not open (in use, no permission, or not there)")
        device = devices[index]
        fmt, subtype = self._pick(device, index, width, height, fps, fourcc)
        locked = device.lockForConfiguration_(None)
        ok, err = locked if isinstance(locked, tuple) else (locked, None)
        if not ok:
            raise CameraError(f"camera {index}: the device refused its configuration ({err})")
        try:
            device.setActiveFormat_(fmt)
            span = CM.CMTimeMake(1, round(fps))
            device.setActiveVideoMinFrameDuration_(span)
            device.setActiveVideoMaxFrameDuration_(span)
        finally:
            device.unlockForConfiguration()
        span_s = float(
            CM.CMTimeGetSeconds(device.activeVideoMinFrameDuration())
        )  # (seconds per frame, not frames: 1/120 at 120 fps)
        got_fps = 1.0 / span_s if span_s > 0 else 0.0
        made = AVF.AVCaptureDeviceInput.alloc().initWithDevice_error_(device, None)
        inp, err = made if isinstance(made, tuple) else (made, None)
        if err is not None or inp is None:
            raise CameraError(f"camera {index} did not open (in use, no permission, or not there): {err}")
        return inp, fmt, subtype, got_fps

    @staticmethod
    def _pick(device: Any, index: int, width: int, height: int, fps: float, fourcc: str) -> tuple[Any, int]:
        """The device's format at the size asked, its MJPEG one when it has it, at a rate that holds `fps`."""
        CoreMedia = _framework("CoreMedia")

        formats = list(device.formats())
        cands = []
        for fmt in formats:
            desc = fmt.formatDescription()
            if _dims(desc) != (width, height):
                continue
            subtype = int(CoreMedia.CMFormatDescriptionGetMediaSubType(desc))
            rates = [(float(r.minFrameRate()), float(r.maxFrameRate())) for r in fmt.videoSupportedFrameRateRanges()]
            exact = any(lo <= fps <= hi for lo, hi in rates)
            cands.append(((subtype != JPEG_SUBTYPE) + (not exact), fmt, subtype))
        if not cands:
            w0, h0 = _dims(formats[0].formatDescription()) if formats else (0, 0)
            raise CameraError(f"camera {index} gave {w0}x{h0} for {width}x{height} {fourcc} (the mode is not offered)")
        cands.sort(key=lambda c: c[0])
        return cands[0][1], cands[0][2]

    def stop(self) -> None:
        if self._session is not None:
            Foundation = _framework("Foundation")

            Foundation.NSNotificationCenter.defaultCenter().removeObserver_(self._delegate)
            self._session.stopRunning()
            if self._out is not None:  # (set with the session in begin)
                self._out.setSampleBufferDelegate_queue_(None, None)  # (the output releases the queue it retained)
            self._session = self._delegate = self._out = self._queue = None


_DELEGATE: Any = None


def _delegate_class() -> Any:
    """The capture delegate: per frame it hands the sample buffer to `begin`'s callback, on the capture queue.
    Built lazily so this module imports off macOS too."""
    global _DELEGATE
    if _DELEGATE is None:
        Foundation = _framework("Foundation")

        class _Delegate(Foundation.NSObject):
            def captureOutput_didOutputSampleBuffer_fromConnection_(
                self, _output: Any, sample: Any, _connection: Any
            ) -> None:
                self._on_frame(sample)

            def sessionError_(self, note: Any) -> None:
                self._on_error(note)

        _DELEGATE = _Delegate
    return _DELEGATE
