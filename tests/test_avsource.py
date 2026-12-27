"""The AVFoundation capture (vision/avsource.py) behind a fake backend that pushes frames into the callback: the mode it
refuses, lazy decoding, the newest frame winning, a camera that dies or stalls (an error, not a ball never seen), close during a
read, and the capture queue's priority read back. What macOS does with the queue and the session is measured on felix (#2149)."""

import sys
import threading
import time

import numpy as np
import pytest

from vision import avsource, camopen
from vision.avsource import AvSource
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
