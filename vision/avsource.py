"""AvSource: the USB camera through AVFoundation directly (PyObjC), asking for the pixel format the CoreMediaIO graph delivers without a
conversion, where OpenCV's backend always asks for 32BGRA (cap_avfoundation_mac.mm: `kCVPixelFormatType_32BGRA`, no property changes it;
`CAP_PROP_FOURCC` is not handled on macOS, so UsbSource's MJPG request is a no-op there).

Why (#550): on felix, camd at the ball profile (108 fps, 1280x960) with nothing to decode spent ~60 % of a core in the capture graph's
`VTPixelTransferSessionTransferImage` (sample of 2026-12-13): the system converting every frame to BGRA before camd sees it, which
`Source.read`'s `want` cannot gate. A format the decoder emits as it is (4:2:2 or 4:2:0 YpCbCr) may make that transfer a pass-through.
Whether it does is measured, per format, by `python -m vision.avprobe` on felix (a REAL-free window: camd stopped; Terminal.app, the
process a person allowed the camera to). Nothing here is used unless camd is started with `--capture av:<format>`.

The same contract as UsbSource (vision/source.py): `read(want)` blocks for the next frame and returns a Grab whose image is a (h, w) gray
uint8, decoded only when `want()` says so; the grab's `t_recv` is the callback's own clock reading; `t_capture` stays None (what
AVFoundation gives OpenCV on macOS: no driver stamp; the sample buffer's presentation stamp is reported by the probe, not used).
PyObjC loads only here, inside `AvSource`, so no process that does not open this source imports it."""

from __future__ import annotations

import functools
import importlib
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import cv2
import numpy as np

from .source import CLOSE_WAIT_S, CameraError, Grab, Source, StampMap, Want, always

STALL_S = 2.0  # s without a frame before the camera counts as gone (a CameraError, as MAX_BAD grabs are for UsbSource)


@dataclass(frozen=True)
class Format:
    code: int  # the CVPixelFormatType (a four-character code)
    full_range: bool  # luma 0..255 (else video range 16..235, stretched to 0..255 to read as the BGRA path's gray does)
    planes: int


def _fcc(s: str) -> int:
    return int.from_bytes(s.encode("ascii"), "big")


FORMATS: dict[str, Format] = {
    "bgra": Format(_fcc("BGRA"), True, 1),  # what OpenCV asks for: the baseline the others are measured against
    "2vuy": Format(_fcc("2vuy"), False, 1),  # 4:2:2 U Y0 V Y1
    "yuvs": Format(_fcc("yuvs"), False, 1),  # 4:2:2 Y0 U Y1 V
    "420v": Format(_fcc("420v"), False, 2),  # 4:2:0 bi-planar, video range: plane 0 is the luma
    "420f": Format(_fcc("420f"), True, 2),  # 4:2:0 bi-planar, full range
}

_VIDEO_RANGE = np.clip(np.round((np.arange(256) - 16) * 255.0 / 219.0), 0, 255).astype(
    np.uint8
)  # luma 16..235 -> 0..255


def format_of(name: str) -> Format:
    if name not in FORMATS:
        raise CameraError(f"pixel format {name!r}: one of {', '.join(FORMATS)}")
    return FORMATS[name]


def gray_of(name: str, planes: list[np.ndarray], w: int, h: int) -> np.ndarray:
    """The (h, w) gray uint8 of a buffer's planes, each plane (rows, bytes per row) as the buffer holds it (rows are padded to a stride).
    Always a copy: the buffer goes back to the camera's pool."""
    fmt = format_of(name)
    p = planes[0]
    if name == "bgra":
        return cv2.cvtColor(np.ascontiguousarray(p[:h, : 4 * w]).reshape(h, w, 4), cv2.COLOR_BGRA2GRAY)
    luma = {"2vuy": p[:h, 1 : 2 * w : 2], "yuvs": p[:h, 0 : 2 * w : 2]}.get(
        name, p[:h, :w]
    )  # (420v/420f: plane 0 is the luma)
    luma = np.ascontiguousarray(luma)
    return luma if fmt.full_range else cv2.LUT(luma, _VIDEO_RANGE)


@functools.cache
def frameworks() -> tuple[Any, Any, Any, Any, Any]:
    """(AVFoundation, CoreMedia, Quartz, dispatch, objc), loaded on the first open: macOS only (PyObjC: `uv run --with pyobjc-framework-avfoundation
    --with pyobjc-framework-coremedia --with pyobjc-framework-quartz --with pyobjc-framework-libdispatch`; not a declared dependency until the probe
    shows a format worth it), and only a process that opens this source."""
    try:
        mods = [importlib.import_module(n) for n in ("AVFoundation", "CoreMedia", "Quartz", "dispatch", "objc")]
        return mods[0], mods[1], mods[2], mods[3], mods[4]
    except ImportError as e:
        raise CameraError(f"AvSource needs PyObjC on macOS ({e})") from e


@functools.cache
def delegate_class():
    objc = frameworks()[4]
    NSObject = objc.lookUpClass("NSObject")

    class SampleDelegate(NSObject):  # AVCaptureVideoDataOutputSampleBufferDelegate
        def initWithSink_(self, sink):
            self = objc.super(SampleDelegate, self).init()
            self.sink = sink
            return self

        def captureOutput_didOutputSampleBuffer_fromConnection_(self, _output, sample, _connection):
            self.sink(sample)

    return SampleDelegate


def _pick_format(device, w: int, h: int, fps: float, CoreMedia):
    """The device format of w x h whose frame-rate ranges reach `fps` (the fastest such: the camera's own 120 fps mode), or a CameraError
    naming what the device offers."""
    offered, best = [], None
    for f in device.formats():
        d = CoreMedia.CMVideoFormatDescriptionGetDimensions(f.formatDescription())
        top = max((r.maxFrameRate() for r in f.videoSupportedFrameRateRanges()), default=0.0)
        offered.append(f"{d.width}x{d.height}@{top:g}")
        if (d.width, d.height) == (w, h) and top >= fps and (best is None or top > best[0]):
            best = (top, f)
    if best is None:
        raise CameraError(f"camera offers no {w}x{h} mode at {fps:g} fps ({', '.join(offered)})")
    return best[1]


def frame_duration(fmt, fps: float, CoreMedia):
    """The frame duration to set on the device format `fmt` for `fps`. Where a range ends at `fps`, the device's own CMTime: a UVC camera
    offers 1000000/120000480 s for its 120 fps and raises NSInvalidArgumentException on 1/120. 1/fps only inside a wider range."""
    ranges = fmt.videoSupportedFrameRateRanges()
    for r in ranges:
        if abs(r.maxFrameRate() - fps) < 0.01:
            return r.minFrameDuration()
    if any(r.minFrameRate() < fps < r.maxFrameRate() for r in ranges):
        return CoreMedia.CMTimeMake(1, int(round(fps)))
    raise CameraError(
        f"camera offers no {fps:g} fps in this mode ({', '.join(f'{r.maxFrameRate():g}' for r in ranges)})"
    )


class AvSource(Source):
    def __init__(
        self,
        index: int = 0,
        width: int = 1280,
        height: int = 960,
        fps: float = 120.0,
        pixel_format: str = "2vuy",
        clock: Callable[[], float] = time.monotonic,
    ):
        self.fmt, self.name, self.clock = format_of(pixel_format), pixel_format, clock
        AVFoundation, CoreMedia, Quartz, dispatch, _ = frameworks()
        self.cm, self.q = CoreMedia, Quartz
        devices = list(
            AVFoundation.AVCaptureDevice.devicesWithMediaType_(AVFoundation.AVMediaTypeVideo)
        )  # (OpenCV's order: its index is ours)
        if index >= len(devices):
            raise CameraError(f"camera {index} is not there ({len(devices)} video devices)")
        device = devices[index]
        chosen = _pick_format(device, width, height, fps, CoreMedia)
        frame = frame_duration(chosen, fps, CoreMedia)
        self.cv, self.slot, self.seq, self.read_seq = threading.Condition(), None, 0, 0
        self.closed, self.index, self.stamps = False, 0, StampMap()
        session = AVFoundation.AVCaptureSession.alloc().init()
        inp, err = AVFoundation.AVCaptureDeviceInput.deviceInputWithDevice_error_(device, None)
        if inp is None:
            raise CameraError(f"camera {index} did not open (in use, no permission, or not there: {err})")
        out = AVFoundation.AVCaptureVideoDataOutput.alloc().init()
        out.setAlwaysDiscardsLateVideoFrames_(True)  # the newest frame, never a backlog (UsbSource: a one-frame buffer)
        out.setVideoSettings_({str(Quartz.kCVPixelBufferPixelFormatTypeKey): self.fmt.code})
        self._queue = dispatch.dispatch_queue_create(b"sp2.avsource", None)
        self._delegate = delegate_class().alloc().initWithSink_(self._arrived)
        out.setSampleBufferDelegate_queue_(self._delegate, self._queue)
        session.beginConfiguration()
        if not (session.canAddInput_(inp) and session.canAddOutput_(out)):
            raise CameraError(f"camera {index}: the session takes no input or output")
        session.addInput_(inp)
        session.addOutput_(out)
        session.commitConfiguration()
        self.session, self.out = session, out
        d = CoreMedia.CMVideoFormatDescriptionGetDimensions(chosen.formatDescription())
        self.info = {
            "source": f"usb:{index}",
            "capture": f"av:{pixel_format}",
            "requested": {"size": (width, height), "fps": fps, "fourcc": pixel_format},
            "size": (int(d.width), int(d.height)),
            "fps": float(fps),
            "fourcc": _fourcc_of(
                CoreMedia.CMFormatDescriptionGetMediaSubType(chosen.formatDescription())
            ),  # the device's own: MJPG is 'dmb1'
            "exposure": None,
            "auto_exposure": None,
            "exposure_asked_ms": None,
        }
        # The mode is set with the input already in the session, and the device stays locked until the session runs: started unlocked, the session
        # puts its preset's mode back. No preset is set: InputPriority cannot be (#1094). The order is ffmpeg's (libavdevice/avfoundation.m).
        ok, err = device.lockForConfiguration_(None)
        if not ok:
            raise CameraError(f"camera {index}: configuration refused ({err})")
        try:
            device.setActiveFormat_(chosen)
            device.setActiveVideoMinFrameDuration_(frame)
            device.setActiveVideoMaxFrameDuration_(frame)
            session.startRunning()
        finally:
            device.unlockForConfiguration()
        self._wait_first()

    def _arrived(self, sample) -> None:
        """The delegate's queue: the newest sample buffer is kept (the one before it is dropped), a reader woken. Nothing is read from it here."""
        t = self.clock()
        pts = self.cm.CMSampleBufferGetPresentationTimeStamp(sample)
        with self.cv:
            self.slot, self.seq = (sample, t, pts.value / pts.timescale if pts.timescale else None), self.seq + 1
            self.cv.notify_all()

    def _wait_first(self) -> None:
        with self.cv:
            if not self.cv.wait_for(lambda: self.seq > 0, timeout=STALL_S * 2):
                self.close()
                raise CameraError(
                    f"camera {self.info['source']}: no frame in {STALL_S * 2:g} s (no permission for this process, or the mode is not delivered)"
                )
            assert self.slot is not None  # (seq > 0: a frame is in)
            buf = self.cm.CMSampleBufferGetImageBuffer(self.slot[0])
            got = (int(self.q.CVPixelBufferGetWidth(buf)), int(self.q.CVPixelBufferGetHeight(buf)))
            if (
                got != self.info["size"]
            ):  # (what is measured and detected on is the frame delivered, not the mode asked for)
                self.close()
                raise CameraError(
                    f"camera {self.info['source']}: delivers {got[0]}x{got[1]}, not the {self.info['size'][0]}x{self.info['size'][1]} mode set"
                )

    def read(self, want: Want = always) -> Grab | None:
        """The next frame, blocking; None: closed. The buffer is copied to gray only when `want()` says so (the callback never touches it)."""
        with self.cv:
            if not self.cv.wait_for(lambda: self.seq > self.read_seq or self.closed, timeout=STALL_S):
                raise CameraError(
                    f"camera {self.info['source']}: no frame for {STALL_S:g} s (unplugged, or the driver gave up)"
                )
            if self.closed:
                return None
            assert self.slot is not None  # (seq > read_seq: a frame is in)
            sample, t, pts = self.slot
            self.read_seq = self.seq
        img = self._gray(sample) if want() else None
        self.index += 1
        # The presentation stamp is the driver's capture time on the host clock (mach_absolute_time = time.monotonic on macOS), used as
        # it is: no offset, so the age from it is the largest one the stamp allows, never an underestimate (a mapped stamp is).
        # A stamp after the arrival is a clock we do not share: no stamp, not a wrong one.
        capture = pts if pts is not None and pts <= t else None
        return Grab(img, t, capture, self.index - 1)

    def _gray(self, sample) -> np.ndarray:
        return self.gray_of_buffer(self.cm.CMSampleBufferGetImageBuffer(sample))

    def gray_of_buffer(self, buf) -> np.ndarray:
        """The (h, w) gray of a CVPixelBuffer (locked read-only while its planes are copied)."""
        Q = self.q
        Q.CVPixelBufferLockBaseAddress(buf, Q.kCVPixelBufferLock_ReadOnly)
        try:
            w, h = Q.CVPixelBufferGetWidth(buf), Q.CVPixelBufferGetHeight(buf)
            if self.fmt.planes == 1:
                base, stride, rows = Q.CVPixelBufferGetBaseAddress(buf), Q.CVPixelBufferGetBytesPerRow(buf), h
            else:  # (the luma plane is all the detector reads: the chroma plane is never touched)
                base = Q.CVPixelBufferGetBaseAddressOfPlane(buf, 0)
                stride, rows = Q.CVPixelBufferGetBytesPerRowOfPlane(buf, 0), Q.CVPixelBufferGetHeightOfPlane(buf, 0)
            plane = np.frombuffer(base.as_buffer(stride * rows), np.uint8).reshape(rows, stride)
            return gray_of(self.name, [plane], w, h)
        finally:
            Q.CVPixelBufferUnlockBaseAddress(buf, Q.kCVPixelBufferLock_ReadOnly)

    def close(self) -> None:
        with self.cv:
            self.closed = True
            self.cv.notify_all()
        stopper = threading.Thread(target=self.session.stopRunning, daemon=True, name="av-stop")
        stopper.start()
        stopper.join(CLOSE_WAIT_S)  # a stop stuck in the driver is left to it, as UsbSource leaves a read

    def presentation_offset(self) -> float | None:
        """(arrival clock - the newest buffer's presentation stamp) s, the unknown the probe reports: the stamp is on the host clock
        (mach_absolute_time), which is what time.monotonic reads on macOS, so this is the capture-to-callback delay, not a clock offset."""
        with self.cv:
            if self.slot is None or self.slot[2] is None:
                return None
            return self.slot[1] - self.slot[2]


def _fourcc_of(code: int) -> str:
    return int(code).to_bytes(4, "big").decode("latin-1")
