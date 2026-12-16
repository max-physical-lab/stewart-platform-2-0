"""The USB capture (vision/source.py UsbSource) against a hand-made cv2.VideoCapture: the explicit settings and the mode it
refuses, driver stamps and their mapping onto the host's clock, and a camera that stops delivering (an error at the next
`update()`, not a ball never seen)."""

import threading
import time

import cv2
import numpy as np
import pytest

from tests.test_vision_sensor import blank, cam  # noqa: F401  (fixture)
from vision.sensor import VisionSensor
from vision.source import CameraError, StampMap, UsbSource


def test_stamp_map_never_puts_a_stamp_after_its_arrival():
    m = StampMap(window=10)
    for k, jitter in enumerate([0.012, 0.009, 0.015, 0.008, 0.020]):
        stamp = 100.0 + k / 120
        assert m(stamp, 5.0 + k / 120 + jitter) <= 5.0 + k / 120 + jitter + 1e-12


class FakeCap:
    """cv2.VideoCapture, by hand: answers each set() with what `modes` allows, frames with a driver stamp or none."""

    sets: list

    def __init__(self, index, modes=((1280, 960),), stamps=True, die_after=None):
        self.sets, self.size, self.modes, self.stamps, self.k, self.die_after = (
            [],
            (640, 480),
            modes,
            stamps,
            0,
            die_after,
        )

    def isOpened(self):
        return True

    def set(self, prop, v):
        self.sets.append((prop, v))
        if prop in (cv2.CAP_PROP_FRAME_WIDTH, cv2.CAP_PROP_FRAME_HEIGHT):
            w, h = self.size
            self.size = (int(v), h) if prop == cv2.CAP_PROP_FRAME_WIDTH else (w, int(v))
        return True

    def get(self, prop):
        return {
            cv2.CAP_PROP_FRAME_WIDTH: self.size[0] if self.size in self.modes else 640,
            cv2.CAP_PROP_FRAME_HEIGHT: self.size[1] if self.size in self.modes else 480,
            cv2.CAP_PROP_FPS: 120.0,
            cv2.CAP_PROP_FOURCC: float(cv2.VideoWriter.fourcc(*"MJPG")),
            cv2.CAP_PROP_POS_MSEC: 1000.0 + self.k * 1000 / 120 if self.stamps else 0.0,
        }.get(prop, 0.0)

    def grab(self):
        self.k += 1
        return self.die_after is None or self.k <= self.die_after  # a camera that stops answering

    def retrieve(self):
        return True, blank(960, 1280)

    def release(self):
        pass


def test_usb_source_sets_everything_explicitly_and_refuses_a_mode_it_was_not_given(monkeypatch):
    caps = []
    monkeypatch.setattr(cv2, "VideoCapture", lambda i: caps.append(FakeCap(i)) or caps[-1])
    src = UsbSource(0, 1280, 960, 120.0, "MJPG", exposure_ms=2.0)
    props = dict(caps[0].sets)
    assert props[cv2.CAP_PROP_FOURCC] == cv2.VideoWriter.fourcc(*"MJPG") and props[cv2.CAP_PROP_BUFFERSIZE] == 1
    assert (
        props[cv2.CAP_PROP_FRAME_WIDTH] == 1280
        and props[cv2.CAP_PROP_FRAME_HEIGHT] == 960
        and props[cv2.CAP_PROP_FPS] == 120.0
    )
    assert src.info["size"] == (1280, 960) and src.info["fourcc"] == "MJPG" and src.info["exposure_asked_ms"] == 2.0
    monkeypatch.setattr(cv2, "VideoCapture", lambda i: FakeCap(i, modes=((640, 480),)))
    with pytest.raises(CameraError, match="gave 640x480 for 1280x960"):
        UsbSource(0, 1280, 960, 120.0)
    with pytest.raises(CameraError, match="fourcc"):
        UsbSource(0, fourcc="H264")


def test_usb_source_stamps_from_the_driver_when_it_has_them_else_from_the_host(monkeypatch):
    monkeypatch.setattr(cv2, "VideoCapture", lambda i: FakeCap(i, stamps=True))
    ticks = iter(np.arange(5.0, 6.0, 1 / 120) + 0.004)  # arrivals 4 ms after each exposure, as the stamps advance
    a = UsbSource(0, clock=lambda: next(ticks))
    g = [a.read() for _ in range(3)]
    assert all(x is not None and x.t_capture is not None and x.t_capture <= x.t_recv + 1e-9 for x in g)
    assert g[1] is not None and g[2] is not None and g[1].t_capture is not None and g[2].t_capture is not None
    assert g[2].t_capture - g[1].t_capture == pytest.approx(1 / 120, abs=1e-9)  # driver spacing, not USB jitter
    monkeypatch.setattr(cv2, "VideoCapture", lambda i: FakeCap(i, stamps=False))
    b = UsbSource(0).read()
    assert b is not None and b.t_capture is None


def test_a_usb_camera_that_stops_delivering_is_an_error_at_the_next_update_not_a_ball_never_seen(monkeypatch, cam):  # noqa: F811 cam is the fixture imported above, requested as this test's argument
    monkeypatch.setattr(cv2, "VideoCapture", lambda i: FakeCap(i, die_after=6))  # unplugged after 6 frames
    s = VisionSensor(UsbSource(0), cam)
    s.ended.wait(5)
    assert s.n["frames"] == 6 and s.ended.is_set()
    with pytest.raises(RuntimeError, match="camera stopped.*not delivered"):
        s.update()
    s.stop()


def test_a_few_bad_grabs_are_not_a_dead_camera(monkeypatch):
    class Flaky(FakeCap):
        def grab(self):
            self.k += 1
            return self.k % 3 != 0  # every third grab fails, never five in a row

    monkeypatch.setattr(cv2, "VideoCapture", lambda i: Flaky(i))
    src = UsbSource(0)
    assert all(src.read() is not None for _ in range(10))


def test_closing_does_not_wait_for_ever_on_a_read_stuck_in_the_driver(monkeypatch):
    monkeypatch.setattr(cv2, "VideoCapture", lambda i: FakeCap(i))
    monkeypatch.setattr("vision.source.CLOSE_WAIT_S", 0.05)
    src = UsbSource(0)
    with src.lock:  # a reader holding the device
        t0 = time.monotonic()
        threading.Thread(target=src.close).start()
        time.sleep(0.2)
    assert src.closed and time.monotonic() - t0 < 2.0
    assert src.read() is None
