"""The AVFoundation capture (vision/avsource.py). `AvSource` is judged behind a fake backend that pushes frames into the
callback (lazy decoding, the newest winning, a camera that dies or stalls, close during a read); the real backend
(`_AvBackend`) against stand-in framework modules through the `_framework` seam (the mode it picks and reads back, the
order it configures in, every refusal), because a fake backend cannot see the real one's mistakes (#2149); and the frame
path — the real delegate class, a real sample buffer, the decode — against the real frameworks on a Mac, which the
stand-ins hid two faults in. Stand-ins remain for the failures (a readback or a release that fails)."""

import contextlib
import logging
import sys
import threading
import time
from types import SimpleNamespace
from typing import Any

import cv2
import numpy as np
import pytest

from core import threadqos
from hw.beat import Beat
from tests.allowance import allowed
from tests.test_beat import KNOWN, arrivals
from vision import avsource, camopen
from vision.avsource import AvSource, _AvBackend, _Held
from vision.source import CameraError


class FakeBackend:
    """Stands in for _AvBackend: records the callback, does not open anything."""

    def __init__(self, size=(1280, 960), fps=120.0, fourcc="MJPG"):
        self.size, self.fps, self.fourcc = size, fps, fourcc
        self.stopped = False

    def begin(self, index, width, height, fps, fourcc, push, died):
        self.push, self.died = push, died
        return {"size": self.size, "fps": self.fps, "fourcc": self.fourcc}

    def stop(self):
        self.stopped = True


def _src(backend=None, **kw):
    backend = backend or FakeBackend()
    decoded = []
    src = AvSource(0, backend=backend, decode=lambda f: decoded.append(f) or f, **kw)
    return src, backend, decoded


def _frame(k):
    return np.full((2, 2, 3), k, np.uint8)


def test_a_mode_the_camera_does_not_give_is_refused():
    with pytest.raises(CameraError, match="gave 640x480 for 1280x960"):
        AvSource(0, backend=FakeBackend(size=(640, 480)))
    with pytest.raises(CameraError, match="fourcc"):
        AvSource(0, fourcc="H264", backend=FakeBackend())


def test_a_frame_is_decoded_only_when_wanted_and_the_newest_wins():
    src, backend, decoded = _src()
    backend.push(_frame(1), 1.0)
    backend.push(_frame(2), 2.0)
    backend.push(_frame(3), 3.0)
    g = src.read(lambda: False)
    assert g is not None and g.image is None and decoded == []  # (not decoded: `want` said no)
    assert (g.t_recv, g.t_capture, g.index) == (3.0, None, 0)  # (the newest, stamped when it arrived)
    assert src.info["passed_over"] == 2
    f4 = _frame(4)
    backend.push(f4, 4.0)
    g = src.read()
    assert (
        g is not None
        and g.image is not None
        and len(decoded) == 1
        and decoded[0] is f4
        and float(g.image[0, 0, 0]) == 4.0
        and g.index == 1
    )
    src.close()


def test_close_during_a_read_returns_none_and_stops_the_backend():
    src, backend, _ = _src()
    got = []
    t = threading.Thread(target=lambda: got.append(src.read()))
    t.start()
    time.sleep(0.1)
    src.close()
    t.join(2)
    assert got == [None] and backend.stopped and src.read() is None


def test_a_camera_whose_session_ends_is_an_error_not_a_ball_never_seen():
    src, backend, _ = _src()
    backend.died("camera usb:0: the capture session ended (unplugged)")
    with pytest.raises(CameraError, match="unplugged"):
        src.read()
    src.close()


def test_a_camera_that_stops_delivering_is_an_error(monkeypatch):
    monkeypatch.setattr(avsource, "STALL_S", 0.02)
    src, backend, _ = _src()
    t0 = time.monotonic()
    with pytest.raises(CameraError, match="frames in a row not delivered"):
        src.read()
    assert time.monotonic() - t0 < 2.0
    backend.push(_frame(1), 1.0)  # (a frame after the error does not revive it: the caller owns the restart)
    src.close()


def test_open_camera_picks_avfoundation_on_macos_and_opencv_elsewhere(monkeypatch):
    made = []

    class Fake:
        def __init__(self, *a, **k):
            made.append(self.__class__.__name__)

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(camopen, "AvSource", type("Av", (Fake,), {}))
    monkeypatch.setattr(camopen, "UsbSource", type("Usb", (Fake,), {}))
    camopen.open_camera(None, 120.0)
    monkeypatch.setattr(sys, "platform", "linux")
    camopen.open_camera(None, 120.0)
    assert made == ["Av", "Usb"]


@pytest.mark.skipif(sys.platform == "darwin", reason="the real backend opens a camera there")
@allowed(premise="off-macOS only: this host is darwin, where the backend would open a camera")
def test_the_avfoundation_backend_off_macos_is_an_error():
    with pytest.raises(CameraError, match="macOS only"):
        AvSource(0)


# The real backend against stand-in frameworks (the `_framework` seam). A format is (w, h, subtype, [(lo, hi), ...]);
# _PB.retained counts the CFRetain/CFRelease the fake Foundation records on it.

_JPEG = 0x6A706567  # 'jpeg'
_OTHER = 0x32595559  # '2YUY'


# A stand-in buffer: `retained` counts the CFRetain/CFRelease the fake Foundation records on it.
_PB = lambda name: SimpleNamespace(name=name, retained=0)


_DEFAULT_FORMATS = [
    (640, 480, _JPEG, [(15, 120)]),  # wrong size
    (1280, 960, _OTHER, [(15, 120)]),  # right size, not MJPEG
    (1280, 960, _JPEG, [(15, 30)]),  # MJPEG, rate cannot hold 120
    (1280, 960, _JPEG, [(30, 120)]),  # the one asked for
]


class _Cur:
    st: Any = None  # (the running _real_backend state: a test drives one backend at a time)


class _Alloc:
    @classmethod
    def alloc(cls):
        return cls()

    def init(self):
        return self


class _Range:
    """One supported rate range with the durations the format itself offers at its ends (1/hi, 1/lo seconds)."""

    def __init__(self, lo, hi):
        self.lo, self.hi = lo, hi
        self.min_dur = SimpleNamespace(value=1, timescale=round(hi))
        self.max_dur = SimpleNamespace(value=1, timescale=round(lo))

    def minFrameRate(self):
        return self.lo

    def maxFrameRate(self):
        return self.hi

    def minFrameDuration(self):
        return self.min_dur

    def maxFrameDuration(self):
        return self.max_dur


class _Fmt:
    def __init__(self, w, h, subtype, rates):
        self.desc, self.rates = SimpleNamespace(width=w, height=h, subtype=subtype), rates
        self.ranges = [_Range(lo, hi) for lo, hi in rates]

    def formatDescription(self):
        return self.desc

    def videoSupportedFrameRateRanges(self):
        return self.ranges


class _Device:
    """Refuses what the real device refuses: a format that is not its own, a duration its active format does not give."""

    def __init__(self):
        self.fmt_objs = [_Fmt(*f) for f in _Cur.st.formats]
        self.active_format = self.min_dur = self.max_dur = None
        self.unlocked = self.locked = False

    def formats(self):
        return self.fmt_objs

    def lockForConfiguration_(self, _err):
        _Cur.st.order.append("lock")
        got = _Cur.st.lock
        self.locked = bool(got[0] if isinstance(got, tuple) else got)
        return got

    def setActiveFormat_(self, fmt):
        if fmt not in self.fmt_objs:
            raise ValueError("NSInvalidArgumentException: the format is not one of the device's formats")
        _Cur.st.order.append("setFormat")
        self.active_format = fmt

    def _duration_supported(self, t):
        if self.active_format is None:
            return False
        return any(
            (t.value, t.timescale) in ((r.min_dur.value, r.min_dur.timescale), (r.max_dur.value, r.max_dur.timescale))
            or (t.value == 1 and r.lo <= t.timescale <= r.hi)
            for r in self.active_format.ranges
        )

    def setActiveVideoMinFrameDuration_(self, t):
        if not self._duration_supported(t):
            raise ValueError("NSInvalidArgumentException: unsupported frame duration")
        self.min_dur = t

    def setActiveVideoMaxFrameDuration_(self, t):
        if not self._duration_supported(t):
            raise ValueError("NSInvalidArgumentException: unsupported frame duration")
        self.max_dur = t

    def activeFormat(self):
        return self.active_format

    def activeVideoMinFrameDuration(self):
        return self.min_dur

    def activeVideoMaxFrameDuration(self):
        return self.max_dur

    def unlockForConfiguration(self):
        _Cur.st.order.append("unlock")
        self.locked, self.unlocked = False, True


class _DevInput(_Alloc):
    def initWithDevice_error_(self, device, _err):
        _Cur.st.input_device = device
        return (self, _Cur.st.input_error)


class _Session(_Alloc):
    def init(self):
        _Cur.st.session = self
        return self

    def canAddInput_(self, _inp):
        return _Cur.st.can_input

    def addInput_(self, inp):
        _Cur.st.order.append("addInput")
        _Cur.st.added_input = inp

    def beginConfiguration(self):
        _Cur.st.order.append("beginConfiguration")

    def commitConfiguration(self):
        _Cur.st.order.append("commitConfiguration")

    def canAddOutput_(self, _out):
        return _Cur.st.can_output

    def addOutput_(self, out):
        _Cur.st.added_output = out

    def startRunning(self):
        _Cur.st.order.append("startRunning")
        dev = _Cur.st.device
        if _Cur.st.always_reset or not dev.locked:  # (started unlocked, the session puts its preset's format back)
            dev.active_format = dev.fmt_objs[0]
            dev.min_dur = dev.max_dur = dev.fmt_objs[0].ranges[0].min_dur
        _Cur.st.started = True

    def isRunning(self):
        return _Cur.st.session_running and _Cur.st.started

    def stopRunning(self):
        _Cur.st.stopped, _Cur.st.started = True, False


class _Output(_Alloc):
    def setVideoSettings_(self, settings):
        if _Cur.st.settings_error:
            raise RuntimeError(_Cur.st.settings_error)
        _Cur.st.settings = settings

    def setAlwaysDiscardsLateVideoFrames_(self, yes):
        _Cur.st.discards = yes

    def setSampleBufferDelegate_queue_(self, delegate, queue):
        _Cur.st.delegate, _Cur.st.queue = delegate, queue


class _Discovery:
    @classmethod
    def discoverySessionWithDeviceTypes_mediaType_position_(cls, types, media, position):
        _Cur.st.discovery = (types, media, position)
        return SimpleNamespace(devices=lambda: [_Cur.st.device])


class _NSObject(_Alloc):
    pass


def _real_backend(monkeypatch, **over):
    """Stand-in AVFoundation/CoreMedia/Foundation/Quartz/dispatch modules in `avsource._framework`, a device whose formats
    are `over`'s (`formats`: the right-size MJPEG at a rate holding 120 last, worse candidates first), and the queue
    readback the first callback will report. Returns (state, clock cell) to drive and to judge."""
    st = SimpleNamespace(
        formats=_DEFAULT_FORMATS,
        lock=(True, None),
        session_running=True,
        can_input=True,
        can_output=True,
        input_error=None,
        queue_fail=False,
        discovery=None,
        attrs=[],
        queues=[],
        observers=[],
        removed=[],
        stopped=False,
        started=False,
        settings=None,
        discards=None,
        preset=None,
        delegate=None,
        queue=None,
        added_input=None,
        added_output=None,
        session=None,
        input_device=None,
        device=None,
        order=[],
        always_reset=False,
        settings_error=None,
    )
    for k, v in over.items():
        setattr(st, k, v)
    _Cur.st = st
    st.device = _Device()
    center = SimpleNamespace(
        addObserver_selector_name_object_=lambda obs, sel, name, obj: st.observers.append((obs, sel, name, obj)),
        removeObserver_=lambda obs: st.removed.append(obs),
    )
    fakes = {
        "AVFoundation": SimpleNamespace(
            AVCaptureDeviceTypeExternal="external",
            AVCaptureDeviceTypeBuiltInWideAngleCamera="wide",
            AVMediaTypeVideo="video",
            AVCaptureDevicePositionUnspecified="unspecified",
            AVCaptureSessionPresetHigh="high",
            AVCaptureSessionPresetInputPriority="inputPriority",
            AVCaptureSessionRuntimeErrorNotification="runtime-error",
            AVCaptureDeviceWasDisconnectedNotification="disconnected",
            AVCaptureSessionWasInterruptedNotification="interrupted",
            AVCaptureDeviceDiscoverySession=_Discovery,
            AVCaptureDeviceInput=_DevInput,
            AVCaptureSession=_Session,
            AVCaptureVideoDataOutput=_Output,
        ),
        "CoreMedia": SimpleNamespace(
            CMVideoFormatDescriptionGetDimensions=lambda d: SimpleNamespace(width=d.width, height=d.height),
            CMFormatDescriptionGetMediaSubType=lambda d: d.subtype,
            CMTimeMake=lambda v, ts: SimpleNamespace(value=v, timescale=ts),
            CMTimeGetSeconds=lambda t: t.value / t.timescale if t.timescale else float("nan"),
            CMSampleBufferGetImageBuffer=lambda s: s.pb,
        ),
        "objc": SimpleNamespace(autorelease_pool=lambda: contextlib.nullcontext()),
        "Foundation": SimpleNamespace(
            NSObject=_NSObject,
            NSNotificationCenter=SimpleNamespace(defaultCenter=lambda: center),
            CFRetain=lambda pb: setattr(pb, "retained", pb.retained + 1),
            CFRelease=lambda pb: setattr(pb, "retained", pb.retained - 1),
        ),
        "Quartz": SimpleNamespace(
            kCVPixelBufferWidthKey="width",
            kCVPixelBufferHeightKey="height",
            kCVPixelBufferPixelFormatTypeKey="pixelFormat",
            kCVPixelFormatType_32BGRA=0x42475241,
        ),
        "dispatch": SimpleNamespace(
            dispatch_queue_attr_make_with_qos_class=lambda attr, cls, rel: (
                st.attrs.append((attr, cls, rel)) or ("attr", cls, rel)
            ),
            dispatch_queue_create=lambda label, attr: (
                None if st.queue_fail else st.queues.append(SimpleNamespace(label=label, attr=attr)) or st.queues[-1]
            ),
        ),
    }
    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.setattr(avsource, "_DELEGATE", None)
    monkeypatch.setattr(avsource, "_framework", lambda name: fakes[name])

    def readback():
        return (0x21, 46)

    monkeypatch.setattr(avsource, "_queue_readback", readback)
    return st, [100.0]


def _open(monkeypatch, **over):
    st, clock = _real_backend(monkeypatch, **over)
    src = AvSource(0, backend=_AvBackend(lambda: clock[0]), clock=lambda: clock[0], decode=lambda f: f.pb)
    return src, st, clock


def test_the_real_backend_picks_and_reads_back_the_mode(monkeypatch):
    src, st, _clock = _open(monkeypatch)
    dev = st.device
    assert dev.active_format is dev.fmt_objs[3]  # (right size, MJPEG, a rate holding 120: not the first candidate)
    assert dev.min_dur is dev.fmt_objs[3].ranges[0].min_dur  # (the format's own duration at its top rate, 1/120 s)
    assert dev.max_dur is dev.min_dur
    assert dev.unlocked
    assert src.info["size"] == (1280, 960) and src.info["fourcc"] == "MJPG"
    assert src.info["fps"] == pytest.approx(120.0)  # (frames per second: CMTimeGetSeconds gives 1/120 s per frame)
    assert st.discovery == (["external", "wide"], "video", "unspecified")
    assert st.input_device is dev
    assert st.preset is None and st.discards is True  # (no preset asked: macOS refuses InputPriority, see below)
    assert st.settings == {"width": 1280, "height": 960, "pixelFormat": 0x42475241}
    assert st.observers == [
        (st.delegate, "sessionError:", "runtime-error", st.session),
        (st.delegate, "deviceDisconnected:", "disconnected", dev),
        (st.delegate, "sessionInterrupted:", "interrupted", st.session),
    ]
    assert st.order.index("addInput") < st.order.index("beginConfiguration") < st.order.index("lock")
    assert st.order.index("setFormat") < st.order.index("commitConfiguration") < st.order.index("startRunning")
    assert st.order.index("startRunning") < st.order.index("unlock") and not dev.locked
    src.close()


def test_the_capture_queue_is_made_at_user_interactive_and_stop_clears_it(monkeypatch):
    src, st, _clock = _open(monkeypatch)
    assert st.attrs == [(None, 0x21, 0)]  # (the capture queue at user-interactive, no relative-priority shift)
    assert st.queue is st.queues[0] and st.queue.label == b"sp2.camera"
    delegate = st.delegate
    src.close()
    assert st.stopped and st.removed == [delegate]  # (`stop` unobserves the delegate and clears the output)
    assert st.queue is None and st.delegate is None


_PICK_OK = [  # (rates the format offers, rate asked, range end whose own duration is taken)
    ([(15, 120.00048)], 120.0, "min"),  # (top end a hair over: the camera that says 120.00048 opens at 120)
    ([(120.00048, 120.00048)], 120.0, "min"),  # (a discrete rate a hair over)
    ([(30.00024, 240)], 30.0, "max"),  # (bottom end a hair over: 30.00024 opens at 30)
    ([(15, 119.9995)], 120.0, "min"),  # (top end a hair under)
    ([(120.5, 240)], 120.0, "max"),  # (bottom within 0.5 % of the rate asked: 0.5 of 0.6 allowed)
]
_PICK_BAD = [([(15, 30)], 120.0), ([(15, 119.0)], 120.0), ([(121.0, 240)], 120.0)]  # (beyond the tolerance)


def test_pick_takes_the_range_end_within_the_readbacks_tolerance(monkeypatch):
    for rates, fps, end in _PICK_OK:
        st, _clock = _real_backend(monkeypatch, formats=[(1280, 960, _JPEG, rates)])
        fmt, dur = _AvBackend._pick(st.device, 0, 1280, 960, fps, "MJPG")
        rng = fmt.ranges[0]
        assert dur is (rng.min_dur if end == "min" else rng.max_dur), (rates, fps)
    for rates, fps in _PICK_BAD:
        st, _clock = _real_backend(monkeypatch, formats=[(1280, 960, _JPEG, rates)])
        with pytest.raises(CameraError, match="no 1280x960 format at"):
            _AvBackend._pick(st.device, 0, 1280, 960, fps, "MJPG")


_REFUSALS = [
    ({"lock": (False, "busy in use")}, "refused its configuration"),
    ({"lock": False}, "refused its configuration"),
    ({"can_input": False}, "did not open"),
    ({"can_output": False}, "did not open"),
    ({"input_error": "no device"}, "did not open"),
    ({"queue_fail": True}, "capture queue could not be made"),
    ({"session_running": False}, "did not open"),  # (startRunning asked, isRunning said no)
    ({"formats": [(640, 480, _JPEG, [(15, 120)])]}, "gave 640x480 for 1280x960"),  # (no format at the size)
    (
        {"formats": [(1280, 960, _JPEG, [(15, 30)]), (1280, 960, _OTHER, [(30, 60)])]},
        r"no 1280x960 format at 120 fps.*15-30.*30-60",
    ),  # (the rates there are named)
]


@pytest.mark.parametrize("over,match", _REFUSALS)
def test_the_real_backend_refuses_what_it_cannot_configure(monkeypatch, over, match):
    st, clock = _real_backend(monkeypatch, **over)
    with pytest.raises(CameraError, match=match):
        AvSource(0, backend=_AvBackend(lambda: clock[0]), clock=lambda: clock[0], decode=lambda f: f.pb)
    assert "formats" not in over or not st.session  # (a pick that fails makes no session)


def test_a_framework_failure_becomes_a_camera_error_and_leaves_nothing_running(monkeypatch):
    st, clock = _real_backend(monkeypatch, settings_error="NSInvalidArgumentException: bad settings")
    with pytest.raises(CameraError) as e:
        AvSource(0, backend=_AvBackend(lambda: clock[0]), clock=lambda: clock[0], decode=lambda f: f.pb)
    assert isinstance(e.value.__cause__, RuntimeError)  # (the original failure, as the cause)
    assert st.device.unlocked and not st.device.locked  # (released on the failure path too)
    assert st.stopped and not st.session.isRunning()  # (stop undid the setup: nothing left running)


def test_a_session_reset_on_start_is_refused_saying_both_rates(monkeypatch):
    st, clock = _real_backend(monkeypatch, always_reset=True)
    with pytest.raises(CameraError, match="asked 1280x960 at 120 fps, the device runs 640x480 at 120 fps"):
        AvSource(0, backend=_AvBackend(lambda: clock[0]), clock=lambda: clock[0], decode=lambda f: f.pb)
    assert st.device.unlocked and not st.device.locked
    assert st.stopped and not st.session.isRunning()


def test_a_callback_failure_retains_nothing_or_keeps_the_slot(monkeypatch, caplog):
    st, clock = _real_backend(monkeypatch)

    def boom_readback():
        raise RuntimeError("thread_info went away")

    monkeypatch.setattr(avsource, "_queue_readback", boom_readback)  # (after _real_backend installed its own)
    src = AvSource(0, backend=_AvBackend(lambda: clock[0]), clock=lambda: clock[0], decode=lambda f: f.pb)
    pbs = [_PB(str(i)) for i in range(3)]
    with caplog.at_level(logging.WARNING, logger="vision.camd"):
        for pb in pbs:  # (nothing raises out of the delegate)
            st.delegate.captureOutput_didOutputSampleBuffer_fromConnection_(None, SimpleNamespace(pb=pb), None)
    assert all(pb.retained == 0 for pb in pbs)  # (the readback runs before retaining: nothing to give back)
    said = [r for r in caplog.records if "a capture callback failed (readback)" in r.getMessage()]
    assert len(said) == 1  # (the first failure of the kind, not each frame's)
    src.close()
    st, clock = _real_backend(monkeypatch)  # (fresh state, and its working readback back)
    src = AvSource(0, backend=_AvBackend(lambda: clock[0]), clock=lambda: clock[0], decode=lambda f: f.pb)

    real_event = avsource.event

    def boom_event(*a, **k):
        raise RuntimeError("the log went away")

    monkeypatch.setattr(avsource, "event", boom_event)  # (_push raises at its log line, after taking the frame)
    pb = _PB("1")
    st.delegate.captureOutput_didOutputSampleBuffer_fromConnection_(None, SimpleNamespace(pb=pb), None)
    assert pb.retained == 1  # (kept in the slot: the callback does not give back what the slot holds)
    monkeypatch.setattr(avsource, "event", real_event)
    g = src.read()
    assert g is not None and g.image is pb and pb.retained == 0
    src.close()


def test_disconnect_and_interruption_end_the_source_at_once(monkeypatch):
    src, st, _clock = _open(monkeypatch)
    st.delegate.deviceDisconnected_(SimpleNamespace())
    with pytest.raises(CameraError, match="was disconnected"):
        src.read()
    src.close()
    src, st, _clock = _open(monkeypatch)
    st.delegate.sessionInterrupted_(SimpleNamespace(userInfo=lambda: {"reason": "in use"}))
    with pytest.raises(CameraError, match="was interrupted"):
        src.read()
    src.close()


def _boom(_pb):
    raise RuntimeError("CFRelease went away")


def test_a_close_whose_release_fails_still_stops_the_backend():
    src, backend, _decoded = _src()
    backend.push(_Held(object(), _boom), 1.0)
    src.close()  # (the failed release is said, not raised: the stop behind it still runs)
    assert backend.stopped and src.read() is None


def test_a_superseded_release_that_fails_still_wakes_the_reader():
    src, backend, _decoded = _src()
    backend.push(_Held(object(), _boom), 1.0)
    backend.push(_frame(2), 2.0)  # (supersedes the first: its release fails on the way to the wakeup)
    g = src.read()
    assert g is not None and g.image is not None and float(g.image[0, 0, 0]) == 2.0 and g.t_recv == 2.0
    src.close()


def test_the_capture_queue_priority_is_said_at_the_level_it_is_worth(caplog):
    for prio, level in [(46, logging.INFO), (45, logging.WARNING)]:  # (46: the class asked for; 45: frames wait)
        src, backend, _decoded = _src()
        with caplog.at_level(logging.INFO, logger="vision.camd"):
            backend.push(_frame(1), 1.0, 0x21, prio)
        said = [r for r in caplog.records if "capture queue class" in r.getMessage()]
        assert len(said) == 1 and said[0].levelno == level
        src.close()
        caplog.clear()


@pytest.mark.skipif(sys.platform != "darwin", reason="the real PyObjC classes exist only on macOS")
@allowed(premise="the real PyObjC classes exist only on macOS: this host is not darwin")
def test_the_real_framework_classes_answer_without_a_camera():
    """The same questions against the real frameworks on a Mac with no camera opened: the session refuses the preset
    this backend no longer asks for, and the output, queue and pool it does make are there."""
    AVF = avsource._framework("AVFoundation")
    session = AVF.AVCaptureSession.alloc().init()
    assert session.canSetSessionPreset_(AVF.AVCaptureSessionPresetInputPriority) is False
    with pytest.raises(ValueError, match="supported preset"):
        session.setSessionPreset_(AVF.AVCaptureSessionPresetInputPriority)
    AVF.AVCaptureVideoDataOutput.alloc().init()
    assert avsource._capture_queue() is not None
    with avsource._framework("objc").autorelease_pool():
        pass


def _real_sample(w=5, h=4):
    """A real 32BGRA CVPixelBuffer of known colours in a real CMSampleBuffer, and the gray picture it must decode to.
    The buffer's own row stride is used (padding past the last pixel is poisoned): the decode must honour it."""
    Quartz = avsource._framework("Quartz")
    CM = avsource._framework("CoreMedia")

    pb = Quartz.CVPixelBufferCreate(None, w, h, Quartz.kCVPixelFormatType_32BGRA, None, None)[1]
    row = Quartz.CVPixelBufferGetBytesPerRow(pb)
    flat = np.full(row * h, 0xEE, np.uint8).reshape(h, row)
    yy, xx = np.mgrid[0:h, 0:w]
    want = np.stack([(xx * 37 + yy * 11) % 256, (xx * 17 + yy * 29) % 256, (xx * 53 + yy * 7) % 256], -1).astype(
        np.uint8
    )
    flat[:, : w * 4] = np.dstack([want, np.full((h, w, 1), 255, np.uint8)]).reshape(h, w * 4)
    Quartz.CVPixelBufferLockBaseAddress(pb, 0)
    raw = Quartz.CVPixelBufferGetBaseAddress(pb)
    np.frombuffer(raw.as_buffer(row * h), np.uint8)[:] = flat.reshape(-1)
    Quartz.CVPixelBufferUnlockBaseAddress(pb, 0)
    desc = CM.CMVideoFormatDescriptionCreateForImageBuffer(None, pb, None)[1]
    sample = CM.CMSampleBufferCreateReadyWithImageBuffer(None, pb, desc, CM.CMSampleTimingInfo(), None)[1]
    return pb, sample, cv2.cvtColor(want, cv2.COLOR_BGR2GRAY)


@pytest.mark.skipif(sys.platform != "darwin", reason="the real PyObjC classes exist only on macOS")
@allowed(premise="the real PyObjC classes exist only on macOS: this host is not darwin")
def test_the_real_delegate_delivers_real_frames_pixel_by_pixel():
    """The frame path against the real frameworks, no camera opened: the real delegate class (which PyObjC refused to
    build while `_drain` was a method of it), a real CMSampleBuffer around a real CVPixelBuffer, 200 callbacks through
    `AvSource.read` — every picture pixel-exact against the known colours and the buffer's retain count back where it
    was after each, then a superseded frame released at once, a held frame released by `close`, and at most one held
    beside the one being decoded."""
    CM = avsource._framework("CoreMedia")
    Foundation = avsource._framework("Foundation")

    pb, sample, want = _real_sample()
    clock = [111.0]
    backend = FakeBackend()
    src = AvSource(0, backend=backend, clock=lambda: clock[0])  # (the real decode; only the session is stood in for)
    delegate = avsource._delegate_class().alloc().init()
    delegate._on_frame = _AvBackend(lambda: clock[0])._frame_handler(src._push, CM, Foundation)
    base = Foundation.CFGetRetainCount(pb)
    for _ in range(200):
        delegate.captureOutput_didOutputSampleBuffer_fromConnection_(None, sample, None)
        g = src.read()
        assert (
            g is not None and g.image is not None and np.array_equal(g.image, want) and g.t_recv == 111.0
        )  # (stamped at the callback)
        assert Foundation.CFGetRetainCount(pb) == base
    assert src.info["queue_priority"] == threadqos.priority()  # (the first callback's readback, this thread's)
    delegate.captureOutput_didOutputSampleBuffer_fromConnection_(None, sample, None)
    delegate.captureOutput_didOutputSampleBuffer_fromConnection_(None, sample, None)  # (the first superseded unread)
    assert Foundation.CFGetRetainCount(pb) == base + 1
    g = src.read()
    assert (
        g is not None
        and g.image is not None
        and np.array_equal(g.image, want)
        and Foundation.CFGetRetainCount(pb) == base
    )
    delegate.captureOutput_didOutputSampleBuffer_fromConnection_(None, sample, None)
    assert Foundation.CFGetRetainCount(pb) == base + 1
    src.close()
    assert Foundation.CFGetRetainCount(pb) == base and backend.stopped
    _assert_at_most_one_held_beside_the_decoding(pb, sample, want, delegate, CM, Foundation, clock)


def _assert_at_most_one_held_beside_the_decoding(pb, sample, want, delegate, CM, Foundation, clock):
    """Against real buffers: while one frame is being decoded on the read thread, the next is held and the one after
    supersedes it (released at once) — decoding + held, never three retained."""
    pb2, sample2, _w2 = _real_sample()
    pb3, sample3, _w3 = _real_sample()
    bases = tuple(Foundation.CFGetRetainCount(p) for p in (pb, pb2, pb3))
    entered, release, blocked = threading.Event(), threading.Event(), [True]

    def blocking_decode(_f):
        if blocked[0]:
            blocked[0] = False
            entered.set()
            assert release.wait(5)
        return want

    src2 = AvSource(0, backend=FakeBackend(), clock=lambda: clock[0], decode=blocking_decode)
    delegate._on_frame = _AvBackend(lambda: clock[0])._frame_handler(src2._push, CM, Foundation)
    delegate.captureOutput_didOutputSampleBuffer_fromConnection_(None, sample, None)
    got, t = [], threading.Thread(target=lambda: got.append(src2.read()))
    t.start()
    assert entered.wait(5)  # (the first buffer is being decoded on the read thread)
    delegate.captureOutput_didOutputSampleBuffer_fromConnection_(None, sample2, None)
    delegate.captureOutput_didOutputSampleBuffer_fromConnection_(None, sample3, None)
    held = tuple(Foundation.CFGetRetainCount(p) - b for p, b in zip((pb, pb2, pb3), bases, strict=True))
    assert held == (1, 0, 1)
    release.set()
    t.join(5)
    assert got and got[0] is not None and got[0].image is not None and np.array_equal(got[0].image, want)
    g = src2.read()
    assert g is not None and g.image is not None and np.array_equal(g.image, want)
    src2.close()
    assert tuple(Foundation.CFGetRetainCount(p) for p in (pb, pb2, pb3)) == bases


def test_a_frame_passed_over_is_no_lost_one_to_the_even_beat():
    """The reader misses one frame of seven of a wire that brings them in transfers: the times told stay even."""
    src, backend, _ = _src()
    src.beat = Beat(120.0)
    ready, came = arrivals(1200)
    late = []
    for k in range(1200):
        backend.push(_frame(1), float(came[k]))
        if k % 7:
            g = src.read(lambda: False)
            assert g is not None
            late.append(1e3 * (g.t_recv - ready[k]))
    assert np.ptp(late[KNOWN:]) < 1.0
    src.close()
