"""The AVFoundation capture (vision/avsource.py) behind a fake backend that pushes frames into the callback: the mode it
refuses, lazy decoding, the newest frame winning, a camera that dies or stalls (an error, not a ball never seen), close during a
read, and the capture queue's priority read back. The real backend (_AvBackend) runs against stand-in framework modules
through the `_framework` seam: every value it hands over (size, fps, fourcc, the stamp, the queue it asks for and reads back)
and every refusal (the lock, the session) is judged there, because a fake backend cannot see the real one's mistakes (#2149).
What macOS does with the queue and the session is measured on felix."""

import sys
import threading
import time
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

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


def test_the_queue_priority_is_read_back_once():
    src, backend, _ = _src()
    backend.push(_frame(1), 1.0, 0x21, 46)
    backend.push(_frame(2), 2.0, 0x19, 31)
    assert src.info["queue_priority"] == 46
    src.close()


def test_open_camera_picks_avfoundation_on_macos_and_opencv_with_the_setting(monkeypatch):
    made = []

    class Fake:
        def __init__(self, *a, **k):
            made.append(self.__class__.__name__)

    monkeypatch.setattr(sys, "platform", "darwin")
    monkeypatch.delenv("SP2_CAMERA_BACKEND", raising=False)
    monkeypatch.setattr(camopen, "AvSource", type("Av", (Fake,), {}))
    monkeypatch.setattr(camopen, "UsbSource", type("Usb", (Fake,), {}))
    camopen.open_camera(None, 120.0)
    monkeypatch.setenv("SP2_CAMERA_BACKEND", "opencv")
    camopen.open_camera(None, 120.0)
    monkeypatch.setattr(sys, "platform", "linux")
    monkeypatch.delenv("SP2_CAMERA_BACKEND", raising=False)
    camopen.open_camera(None, 120.0)
    assert made == ["Av", "Usb", "Usb"]


@pytest.mark.skipif(sys.platform == "darwin", reason="the real backend opens a camera there")
def test_the_avfoundation_backend_off_macos_is_an_error_naming_the_way_back():
    with pytest.raises(CameraError, match="macOS only.*SP2_CAMERA_BACKEND=opencv"):
        AvSource(0)


# The real backend against stand-in frameworks (the `_framework` seam). A format is (w, h, subtype, [(lo, hi), ...]);
# _PB.retained counts the CFRetain/CFRelease the fake Foundation records on it.

_JPEG = 0x6A706567  # 'jpeg'
_OTHER = 0x32595559  # '2YUY'


class _PB:
    def __init__(self, name):
        self.name, self.retained = name, 0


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


class _Fmt:
    def __init__(self, w, h, subtype, rates):
        self.desc, self.rates = SimpleNamespace(width=w, height=h, subtype=subtype), rates

    def formatDescription(self):
        return self.desc

    def videoSupportedFrameRateRanges(self):
        return [SimpleNamespace(minFrameRate=lambda lo=lo: lo, maxFrameRate=lambda hi=hi: hi) for lo, hi in self.rates]


class _Device:
    def __init__(self):
        self.fmt_objs = [_Fmt(*f) for f in _Cur.st.formats]
        self.active_format = self.min_dur = self.max_dur = None
        self.unlocked = False

    def formats(self):
        return self.fmt_objs

    def lockForConfiguration_(self, _err):
        return _Cur.st.lock

    def setActiveFormat_(self, fmt):
        self.active_format = fmt

    def setActiveVideoMinFrameDuration_(self, t):
        self.min_dur = t

    def setActiveVideoMaxFrameDuration_(self, t):
        self.max_dur = t

    def activeVideoMinFrameDuration(self):
        return self.min_dur

    def unlockForConfiguration(self):
        self.unlocked = True


class _DevInput(_Alloc):
    def initWithDevice_error_(self, device, _err):
        _Cur.st.input_device = device
        return (self, _Cur.st.input_error)


class _Session(_Alloc):
    def init(self):
        _Cur.st.session = self
        return self

    def setSessionPreset_(self, preset):
        _Cur.st.preset = preset

    def canAddInput_(self, _inp):
        return _Cur.st.can_input

    def addInput_(self, inp):
        _Cur.st.added_input = inp

    def canAddOutput_(self, _out):
        return _Cur.st.can_output

    def addOutput_(self, out):
        _Cur.st.added_output = out

    def startRunning(self):
        _Cur.st.start_asked = _Cur.st.started = True

    def isRunning(self):
        return _Cur.st.session_running and _Cur.st.started

    def stopRunning(self):
        _Cur.st.stopped, _Cur.st.started = True, False


class _Output(_Alloc):
    def setVideoSettings_(self, settings):
        _Cur.st.settings = settings

    def setAlwaysDiscardsLateVideoFrames_(self, yes):
        _Cur.st.discards = yes

    def setSampleBufferDelegate_queue_(self, delegate, queue):
        _Cur.st.delegate, _Cur.st.queue = delegate, queue

    def sampleBufferCallbackQueue(self):
        return _Cur.st.queue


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
        start_asked=False,
        settings=None,
        discards=None,
        preset=None,
        delegate=None,
        queue=None,
        added_input=None,
        added_output=None,
        session=None,
        readbacks=[],
        input_device=None,
        device=None,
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
            AVCaptureSessionPresetInputPriority="priority",
            AVCaptureSessionRuntimeErrorNotification="runtime-error",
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
        st.readbacks.append(True)
        return (0x21, 46)

    monkeypatch.setattr(avsource, "_queue_readback", readback)
    return st, [100.0]


def _frame_via(delegate, pb):
    delegate.captureOutput_didOutputSampleBuffer_fromConnection_(None, SimpleNamespace(pb=pb), None)


def _open(monkeypatch, **over):
    st, clock = _real_backend(monkeypatch, **over)
    src = AvSource(0, backend=_AvBackend(lambda: clock[0]), clock=lambda: clock[0], decode=lambda f: f.pb)
    return src, st, clock


def test_the_real_backend_picks_and_reads_back_the_mode(monkeypatch):
    src, st, _clock = _open(monkeypatch)
    dev = st.device
    assert dev.active_format is dev.fmt_objs[3]  # (right size, MJPEG, a rate holding 120: not the first candidate)
    assert (dev.min_dur.value, dev.min_dur.timescale) == (1, 120)  # (one frame's duration, 1/120 s)
    assert (dev.max_dur.value, dev.max_dur.timescale) == (1, 120)
    assert dev.unlocked
    assert src.info["size"] == (1280, 960) and src.info["fourcc"] == "MJPG"
    assert src.info["fps"] == pytest.approx(120.0)  # (frames per second: CMTimeGetSeconds gives 1/120 s per frame)
    assert st.discovery == (["external", "wide"], "video", "unspecified")
    assert st.input_device is dev
    assert st.preset == "priority" and st.discards is True
    assert st.settings == {"width": 1280, "height": 960, "pixelFormat": 0x42475241}
    assert st.observers == [(st.delegate, "sessionError:", "runtime-error", st.session)]
    src.close()


def test_the_real_backend_queues_at_user_interactive_and_stamps_the_callback(monkeypatch):
    src, st, clock = _open(monkeypatch)
    assert st.attrs == [(None, 0x21, 0)]  # (user-interactive, no relative-priority shift)
    assert st.queue is st.queues[0] and st.queue.label == b"sp2.camera"
    assert st.added_output.sampleBufferCallbackQueue() is st.queue
    pb1, pb2 = _PB("1"), _PB("2")
    clock[0] = 111.0
    _frame_via(st.delegate, pb1)
    assert pb1.retained == 1 and src.info["queue_priority"] == 46 and len(st.readbacks) == 1
    clock[0] = 999.0  # (the stamp is the callback's, not the read's)
    g = src.read()
    assert g is not None and g.image is pb1 and g.t_recv == 111.0 and pb1.retained == 0
    _frame_via(st.delegate, pb2)
    assert len(st.readbacks) == 1  # (the readback is the first frame's only)
    g = src.read()
    assert g is not None and g.image is pb2 and pb2.retained == 0
    src.close()


def test_superseded_and_held_buffers_are_released(monkeypatch):
    src, st, _clock = _open(monkeypatch)
    pb2, pb3, pb4 = _PB("2"), _PB("3"), _PB("4")
    delegate = st.delegate
    _frame_via(st.delegate, pb2)
    _frame_via(st.delegate, pb3)  # (pb2 superseded unread: released at once, not held beside pb3)
    assert pb2.retained == 0 and pb3.retained == 1
    _frame_via(st.delegate, pb4)
    src.close()
    assert pb3.retained == 0 and pb4.retained == 0  # (close releases the held frame)
    assert st.stopped and st.removed == [delegate]
    assert st.queue is None and st.delegate is None  # (stop clears the output's delegate and queue)


def test_at_most_one_buffer_is_held_beside_the_one_being_decoded(monkeypatch):
    st, clock = _real_backend(monkeypatch)
    entered, release = threading.Event(), threading.Event()

    def decode(f):
        entered.set()
        assert release.wait(5)
        return f.pb

    src = AvSource(0, backend=_AvBackend(lambda: clock[0]), clock=lambda: clock[0], decode=decode)
    pb1, pb2, pb3 = _PB("1"), _PB("2"), _PB("3")
    _frame_via(st.delegate, pb1)
    got = []
    t = threading.Thread(target=lambda: got.append(src.read()))
    t.start()
    assert entered.wait(5)  # (pb1 is being decoded on the read thread)
    _frame_via(st.delegate, pb2)
    _frame_via(st.delegate, pb3)
    assert (pb1.retained, pb2.retained, pb3.retained) == (1, 0, 1)  # (decoding + held: two, never three)
    release.set()
    t.join(5)
    assert got and got[0] is not None and got[0].image is pb1 and pb1.retained == 0
    g = src.read()
    assert g is not None and g.image is pb3 and pb3.retained == 0
    src.close()


_REFUSALS = [
    ({"lock": (False, "busy in use")}, "refused its configuration"),
    ({"lock": False}, "refused its configuration"),
    ({"can_input": False}, "did not open"),
    ({"can_output": False}, "did not open"),
    ({"input_error": "no device"}, "did not open"),
    ({"queue_fail": True}, "capture queue could not be made"),
]


@pytest.mark.parametrize("over,match", _REFUSALS)
def test_the_real_backend_refuses_what_it_cannot_configure(monkeypatch, over, match):
    st, clock = _real_backend(monkeypatch, **over)
    with pytest.raises(CameraError, match=match):
        AvSource(0, backend=_AvBackend(lambda: clock[0]), clock=lambda: clock[0], decode=lambda f: f.pb)


def test_a_session_that_does_not_start_is_refused_and_stopped(monkeypatch):
    st, clock = _real_backend(monkeypatch, session_running=False)
    with pytest.raises(CameraError, match="did not open"):
        AvSource(0, backend=_AvBackend(lambda: clock[0]), clock=lambda: clock[0], decode=lambda f: f.pb)
    assert st.start_asked and st.stopped  # (startRunning was asked, isRunning said no, stop followed)


def test_no_format_at_the_size_asked_is_refused_with_the_size_given(monkeypatch):
    st, clock = _real_backend(monkeypatch, formats=[(640, 480, _JPEG, [(15, 120)])])
    with pytest.raises(CameraError, match="gave 640x480 for 1280x960"):
        AvSource(0, backend=_AvBackend(lambda: clock[0]), clock=lambda: clock[0], decode=lambda f: f.pb)


def test_decode_unwraps_the_retained_buffer(monkeypatch):
    import ctypes

    buf = (ctypes.c_ubyte * 8)(1, 2, 3, 255, 4, 5, 6, 255)  # two BGRA pixels, one row of 8 bytes
    quartz = SimpleNamespace(
        kCVPixelBufferLock_ReadOnly=1,
        CVPixelBufferLockBaseAddress=lambda pb, flags: None,
        CVPixelBufferUnlockBaseAddress=lambda pb, flags: None,
        CVPixelBufferGetHeight=lambda pb: 1,
        CVPixelBufferGetWidth=lambda pb: 2,
        CVPixelBufferGetBytesPerRow=lambda pb: 8,
        CVPixelBufferGetBaseAddress=lambda pb: ctypes.addressof(buf),
    )
    monkeypatch.setattr(avsource, "_framework", lambda name: quartz)
    released = []
    held = _Held(object(), released.append)
    img = avsource._decode_pixel_buffer(held)
    assert img.tolist() == [[[1, 2, 3], [4, 5, 6]]]
    held.release()
    held.release()  # (exactly once)
    assert len(released) == 1
