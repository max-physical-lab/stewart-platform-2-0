"""The USB camera on macOS through our own AVFoundation session, behind the same `Source` interface as `UsbSource`
(vision/source.py): a `read()` blocks for the next frame and returns a `Grab`.

OpenCV's AVFoundation backend takes frames on a dispatch queue it makes with no QoS class (`dispatch_queue_create("cameraQueue",
DISPATCH_QUEUE_SERIAL)` in cap_avfoundation_mac.mm), so that queue runs at the default priority (31) and a frame waits there behind
other programs' work (#2149). Here the queue is made with `dispatch_queue_attr_make_with_qos_class` at user-interactive, and the priority
it really runs at is read back in the first frame's callback (recorded in `info["queue_priority"]`, said in the log: a class that was
asked for says nothing, core/threadqos.py). The frames arrive as 32BGRA pixel buffers, as OpenCV asks for them: macOS decodes the
camera's MJPEG either way, and the turn to a gray image runs only when `read`'s `want` says yes (`UsbSource`'s lazy decode, kept). One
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

import contextlib
import ctypes
import importlib
import logging
import sys
import threading
import time
from collections.abc import Callable
from typing import Any, Protocol

import cv2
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
            "passed_over": 0,  # frames a newer one replaced before the reader took them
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
            if (
                self.beat is not None
            ):  # (every arrival is counted, also one no read will take: that one is no lost frame)
                t = self.beat(t)
            old, self._frame, self._t, self._seq = self._frame, frame, t, self._seq + 1
            self.info["passed_over"] += old is not None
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
            # (consumed or unreadable: released before the next wait, never held beside the slot's next frame)
            _drop(frame)
            if wanted and img is None:
                self.bad += 1
                if self.bad >= MAX_BAD:
                    raise CameraError(f"camera {self.info['source']}: {self.bad} frames in a row not delivered")
                continue
            self.bad = 0
            self.index += 1
            return Grab(img, t, None, self.index - 1)

    def close(self) -> None:
        try:
            with self._cv:
                self._closed = True
                frame, self._frame = self._frame, None  # (the held frame follows the source: released below)
                self._cv.notify_all()
            _drop(frame)
        finally:
            self._backend.stop()  # (a failed release must not leave the session running)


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
    """Release a held buffer if it is one. A release that fails is said and swallowed: every caller drops on its way to a
    wakeup (`notify_all`), a stop or the next camera, and none of those may be skipped for it. `_Held.release` has already
    marked the buffer gone, so the failure is never retried."""
    if isinstance(frame, _Held):
        try:
            frame.release()
        except Exception as e:  # noqa: BLE001 (the wakeup, stop or next camera behind the drop still runs)
            event(_LOG, logging.WARNING, "camera_frame", f"releasing a frame buffer failed: {e!r}")


def _decode_pixel_buffer(pb: Any) -> np.ndarray:
    """A 32BGRA pixel buffer as a gray image (h, w) uint8, the values `COLOR_BGR2GRAY` gives for the same pixels. In one OpenCV call:
    a frame has 8.3 ms, and numpy's strided copy to BGR alone took 4.5 ms of felix's fast core at full clock (#2149)."""
    Quartz = _framework("Quartz")
    pb = pb.pb if isinstance(pb, _Held) else pb

    Quartz.CVPixelBufferLockBaseAddress(pb, Quartz.kCVPixelBufferLock_ReadOnly)
    try:
        h, w, row = (
            Quartz.CVPixelBufferGetHeight(pb),
            Quartz.CVPixelBufferGetWidth(pb),
            Quartz.CVPixelBufferGetBytesPerRow(pb),
        )
        raw = Quartz.CVPixelBufferGetBaseAddress(pb)  # (an objc.varlist, not an int: its `as_buffer` is the bytes)
        rows = np.frombuffer(raw.as_buffer(row * h), np.uint8).reshape(h, row)[:, : w * 4]
        return cv2.cvtColor(rows.reshape(h, w, 4), cv2.COLOR_BGRA2GRAY)
    finally:
        Quartz.CVPixelBufferUnlockBaseAddress(pb, Quartz.kCVPixelBufferLock_ReadOnly)


def _framework(name: str) -> Any:
    """A PyObjC framework module, loaded on use: this module imports anywhere, and they exist only on macOS."""
    return importlib.import_module(name)


JPEG_SUBTYPE = 0x6A706567  # 'jpeg': the subtype of the camera's MJPEG formats


def _dims(desc: Any) -> tuple[int, int]:
    CoreMedia = _framework("CoreMedia")

    d = CoreMedia.CMVideoFormatDescriptionGetDimensions(desc)
    return (int(d.width), int(d.height))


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
        """Whatever the framework refuses becomes a `CameraError` (its cause kept), with `stop` undoing what was set
        up first: `open_camera` tries the next camera on `CameraError` alone, so a raw NSException here would kill camd."""
        if sys.platform != "darwin":
            raise CameraError("AVFoundation capture is macOS only")
        try:
            return self._begin(index, width, height, fps, fourcc, push, died)
        except CameraError:
            self._undo()
            raise
        except Exception as e:
            self._undo()
            raise CameraError(f"camera {index} did not open ({e})") from e

    def _undo(self) -> None:
        with contextlib.suppress(Exception):  # (undo best-effort: the failure being raised is the one that matters)
            self.stop()

    def _begin(self, index: int, width: int, height: int, fps: float, fourcc: str, push: Push, died: Died) -> dict:
        AVF = _framework("AVFoundation")
        CM = _framework("CoreMedia")
        Foundation = _framework("Foundation")
        Quartz = _framework("Quartz")

        device, inp, fmt, duration = self._device(index, width, height, fps, fourcc)
        delegate = _delegate_class().alloc().init()
        delegate._on_frame = self._frame_handler(push, CM, Foundation)
        delegate._on_error = lambda note: died(f"camera usb:{index}: the capture session ended ({note.userInfo()})")
        delegate._on_disconnect = lambda note: died(f"camera usb:{index}: the camera was disconnected")
        delegate._on_interrupt = lambda note: died(
            f"camera usb:{index}: the capture session was interrupted ({note.userInfo()})"
        )
        session = AVF.AVCaptureSession.alloc().init()
        self._session = session  # (from here `stop` can undo every step below)
        if not session.canAddInput_(inp):
            raise CameraError(f"camera {index} did not open (in use, no permission, or not there)")
        session.addInput_(inp)  # (the input first: a session may reset its inputs' format on add, AVCaptureDevice.h)
        session.beginConfiguration()
        locked = committed = False
        try:
            got = device.lockForConfiguration_(None)
            ok, err = got if isinstance(got, tuple) else (got, None)
            if not ok:
                raise CameraError(f"camera {index}: the device refused its configuration ({err})")
            locked = True
            self._apply(device, fmt, duration)
            session.commitConfiguration()
            committed = True
            out = self._open_output(AVF, Quartz, session, index, width, height)
            self._out = out
            self._queue = _capture_queue()
            out.setSampleBufferDelegate_queue_(delegate, self._queue)
            self._delegate = delegate
            self._observe(Foundation, AVF, delegate, session, device)
            session.startRunning()
            if not session.isRunning():
                raise CameraError(f"camera {index} did not open (in use, no permission, or not there)")
            # (read back under the lock, before the unlock below: SDL reads its frame duration back there too)
            return self._readback(CM, device, index, width, height, fps)
        finally:
            # (unlock last, on every path: held through startRunning so the session cannot put its preset's format back)
            if locked:
                device.unlockForConfiguration()
            if not committed:
                session.commitConfiguration()

    def _frame_handler(self, push: Push, CM: Any, Foundation: Any) -> Callable[[Any], None]:
        """The per-frame callback: the queue readback and the stamp are taken before retaining, a sample with no
        image buffer is dropped, and a readback failure is said once. Nothing else is caught here: the clock,
        `CMSampleBufferGetImageBuffer` (NULL, not a raise, for a sample with no image buffer) and `push` have no
        failure a real camera produces, and `_drain` is the last line against an escape (PyObjC would abort)."""
        noted: list[bool] = []
        readback_said = False

        def on_frame(sample: Any) -> None:
            nonlocal readback_said
            cls = prio = None  # (readback and stamp before retaining: a failure there retains nothing)
            if not noted:
                try:
                    cls, prio = _queue_readback()
                except Exception as e:  # noqa: BLE001 a failed readback drops the frame, said once
                    if not readback_said:
                        readback_said = True
                        event(_LOG, logging.WARNING, "camera_frame", f"a capture callback failed (readback): {e!r}")
                    return
            t = self._clock()
            pb = CM.CMSampleBufferGetImageBuffer(sample)
            if pb is None:
                return
            Foundation.CFRetain(pb)  # (not ours to keep: retained until AvSource drops it, _Held)
            held = _Held(pb, Foundation.CFRelease)
            if noted:
                push(held, t)
            else:
                push(held, t, cls, prio)
            noted.append(True)

        return on_frame

    @staticmethod
    def _apply(device: Any, fmt: Any, duration: Any) -> None:
        """The format and frame durations, set on the device under the lock the caller holds through `startRunning`."""
        device.setActiveFormat_(fmt)
        device.setActiveVideoMinFrameDuration_(duration)
        device.setActiveVideoMaxFrameDuration_(duration)

    @staticmethod
    def _open_output(AVF: Any, Quartz: Any, session: Any, index: int, width: int, height: int) -> Any:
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
        return out

    def _observe(self, Foundation: Any, AVF: Any, delegate: Any, session: Any, device: Any) -> None:
        center = Foundation.NSNotificationCenter.defaultCenter()
        center.addObserver_selector_name_object_(
            delegate, "sessionError:", AVF.AVCaptureSessionRuntimeErrorNotification, session
        )
        center.addObserver_selector_name_object_(
            delegate, "deviceDisconnected:", AVF.AVCaptureDeviceWasDisconnectedNotification, device
        )
        center.addObserver_selector_name_object_(
            delegate, "sessionInterrupted:", AVF.AVCaptureSessionWasInterruptedNotification, session
        )

    @staticmethod
    def _readback(CM: Any, device: Any, index: int, width: int, height: int, fps: float) -> dict:
        """What the device runs after the start, read back from it — against what was asked, both said on a mismatch."""
        active = device.activeFormat()
        size = _dims(active.formatDescription())
        subtype = int(CM.CMFormatDescriptionGetMediaSubType(active.formatDescription()))
        span_min = float(CM.CMTimeGetSeconds(device.activeVideoMinFrameDuration()))
        span_max = float(CM.CMTimeGetSeconds(device.activeVideoMaxFrameDuration()))
        got_fps = 1.0 / span_min if span_min > 0 else 0.0
        if (
            size != (width, height)
            or span_min <= 0
            or abs(span_min - span_max) > 1e-9
            or abs(got_fps - fps) > 0.005 * max(fps, 1.0)
        ):
            raise CameraError(
                f"camera {index}: asked {width}x{height} at {fps:g} fps, "
                f"the device runs {size[0]}x{size[1]} at {got_fps:g} fps (the session changed its format)"
            )
        return {"size": size, "fps": got_fps, "fourcc": _fourcc_name(subtype)}

    def _device(self, index: int, width: int, height: int, fps: float, fourcc: str) -> tuple[Any, Any, Any, Any]:
        """The `index`-th video device, the input made from it, and the format at the size and rate asked with the frame
        duration that format's own range gives that rate. Configuring the device happens in `begin`, inside the
        session's configuration transaction, after the input is added."""
        AVF = _framework("AVFoundation")

        types = [AVF.AVCaptureDeviceTypeExternal, AVF.AVCaptureDeviceTypeBuiltInWideAngleCamera]
        found = AVF.AVCaptureDeviceDiscoverySession.discoverySessionWithDeviceTypes_mediaType_position_(
            types, AVF.AVMediaTypeVideo, AVF.AVCaptureDevicePositionUnspecified
        )
        devices = list(found.devices())
        if index >= len(devices):
            raise CameraError(f"camera {index} did not open (in use, no permission, or not there)")
        device = devices[index]
        fmt, duration = self._pick(device, index, width, height, fps, fourcc)
        made = AVF.AVCaptureDeviceInput.alloc().initWithDevice_error_(device, None)
        inp, err = made if isinstance(made, tuple) else (made, None)
        if err is not None or inp is None:
            raise CameraError(f"camera {index} did not open (in use, no permission, or not there): {err}")
        return device, inp, fmt, duration

    @staticmethod
    def _pick(device: Any, index: int, width: int, height: int, fps: float, fourcc: str) -> tuple[Any, Any]:
        """The device's format at the size asked, its MJPEG one when it has it, that holds `fps`, with the frame duration
        its own rate range gives that rate: the range's `minFrameDuration` at a rate within the readback's tolerance
        (0.5 %) of its top, its `maxFrameDuration` at its bottom (a camera that says 120.00048 or 30.00024 opens at 120
        or 30; `_readback` judges the result by the same tolerance). A duration fabricated as `CMTimeMake(1, fps)` for a
        rate inside the range need not be one the device accepts."""
        CoreMedia = _framework("CoreMedia")

        tol = 0.005 * max(fps, 1.0)  # (`_readback`'s tolerance, so a pick it accepts is one the readback passes)
        formats = list(device.formats())
        sized = False
        offered: list[str] = []
        cands: list[tuple[bool, Any, int, Any]] = []
        for fmt in formats:
            desc = fmt.formatDescription()
            if _dims(desc) != (width, height):
                continue
            sized = True
            subtype = int(CoreMedia.CMFormatDescriptionGetMediaSubType(desc))
            duration = None
            for r in fmt.videoSupportedFrameRateRanges():
                lo, hi = float(r.minFrameRate()), float(r.maxFrameRate())
                offered.append(f"{lo:g}-{hi:g}")
                if duration is None and lo - tol <= fps <= hi + tol:
                    if abs(fps - hi) <= tol:
                        duration = r.minFrameDuration()
                    elif abs(fps - lo) <= tol:
                        duration = r.maxFrameDuration()
                    elif float(fps).is_integer():  # (inside the range: the whole frame's worth, 1/fps)
                        duration = CoreMedia.CMTimeMake(1, round(fps))
            if duration is not None:
                cands.append(((subtype != JPEG_SUBTYPE), fmt, subtype, duration))
        if not sized:
            w0, h0 = _dims(formats[0].formatDescription()) if formats else (0, 0)
            raise CameraError(f"camera {index} gave {w0}x{h0} for {width}x{height} {fourcc} (the mode is not offered)")
        if not cands:
            rates = ", ".join(sorted(set(offered)))
            raise CameraError(
                f"camera {index}: no {width}x{height} format at {fps:g} fps (rates offered there: {rates})"
            )
        cands.sort(key=lambda c: c[0])
        return cands[0][1], cands[0][3]

    def stop(self) -> None:
        if self._session is None:
            return
        Foundation = _framework("Foundation")

        if self._delegate is not None:
            Foundation.NSNotificationCenter.defaultCenter().removeObserver_(self._delegate)
        self._session.stopRunning()
        if self._out is not None:  # (set with the session in begin)
            self._out.setSampleBufferDelegate_queue_(None, None)  # (the output releases the queue it retained)
        self._session = self._delegate = self._out = self._queue = None


def _drain(body: Callable[[], None]) -> None:
    """Run one capture callback in its own autorelease pool (PyObjC does not drain between dispatch blocks), with no
    exception out: one escaping a PyObjC dispatch callback aborts the process. A module function, not a delegate
    method: PyObjC makes a selector of every method (`_drain` alone would be a 0-argument `drain` and the class
    would not build)."""
    try:
        with _framework("objc").autorelease_pool():
            body()
    except Exception:  # noqa: BLE001 (the callback's own guard logs its failures; this is the last line)
        pass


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
                _drain(lambda: self._on_frame(sample))

            def sessionError_(self, note: Any) -> None:
                _drain(lambda: self._on_error(note))

            def deviceDisconnected_(self, note: Any) -> None:
                _drain(lambda: self._on_disconnect(note))

            def sessionInterrupted_(self, note: Any) -> None:
                _drain(lambda: self._on_interrupt(note))

        _DELEGATE = _Delegate
    return _DELEGATE
