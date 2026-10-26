"""The real camera as the host's sensor: the Frame contract, replay of a recorded video, the USB source's explicit
settings and stamps, a dead camera, and that the sim's own sensor is what `--camera sim` runs."""

import argparse
import dataclasses
import threading
import time

import cv2
import numpy as np
import pytest

from balance.sensor import Frame
from vision import cli, synth
from vision.sensor import VisionSensor
from vision.source import CameraError, Grab, Source, StampMap, UsbSource, VideoSource
from vision.validate import Case, camera, scene


@pytest.fixture(scope="module")
def cam(rig_json):
    return camera()


@pytest.fixture(scope="module")
def clip(cam, tmp_path_factory):
    """12 frames of a ball falling across the view at 120 fps (MJPG), its truth beside it."""
    path = tmp_path_factory.mktemp("clip") / "fall.avi"
    w = cv2.VideoWriter(str(path), cv2.VideoWriter.fourcc(*"MJPG"), 120.0, (cam.w, cam.h), False)
    assert w.isOpened(), "this OpenCV build cannot write MJPG"
    rng, truth = np.random.default_rng(5), []
    for k in range(12):
        c = Case((-40.0 + 6 * k, 20.0 - 3 * k), 600.0 - 40 * k)
        R, x, ball = scene(cam, c)
        px, d = synth.truth(cam, R, ball, 20.0)
        w.write(synth.render(cam, R, x, ball, 20.0, synth.Imaging(), rng))
        truth.append((px, d))
    w.release()
    return path, truth


def drain(s: VisionSensor, n: int, timeout: float = 20.0) -> list[Frame]:
    out, t0 = [], time.monotonic()
    while len(out) < n and time.monotonic() - t0 < timeout:
        out += s.update()
        if s.ended.is_set():
            out += s.update()
            break
        time.sleep(0.002)
    return out


def test_replay_gives_frames_with_the_documented_fields_and_units(cam, clip):
    path, truth = clip
    s = VisionSensor(VideoSource(str(path)), cam)
    frames = drain(s, 12)
    s.stop()
    assert len(frames) == 12
    assert [f.t for f in frames] == pytest.approx([k / 120 for k in range(12)], abs=1e-9)  # the file's clock
    for f, (px, d) in zip(frames, truth):
        assert type(f) is Frame and dataclasses.fields(f) == dataclasses.fields(Frame)
        assert f.ready == pytest.approx(f.t + 0.020)  # the source's declared latency, virtual
        assert f.px is not None and f.px.shape == (2,) and f.d_px is not None
        assert np.hypot(*(f.px - px)) < 1.0  # JPEG on top of the model's pixel noise
        assert abs(f.d_px - d) < 2.5
        assert np.isnan(f.truth).all() and f.xy is None  # no truth on a real machine; the host fills xy
    r = s.report()
    assert r["frames"] == 12 and r["found"] == 12 and r["track"] >= 10 and r["dropped_queue"] == 0
    assert r["stamp"] == "driver" and r["detect_ms"]["mean"] > 0


def test_replay_is_deterministic(cam, clip):
    def run():
        s = VisionSensor(VideoSource(str(clip[0])), cam)
        out = drain(s, 12)
        s.stop()
        return [(f.t, f.ready, *(f.px if f.px is not None else ()), f.d_px) for f in out]
    assert run() == run()


def test_stamp_lag_moves_the_exposure_not_the_arrival(cam, clip):
    s = VisionSensor(VideoSource(str(clip[0])), cam, stamp_lag=0.015)
    f = drain(s, 3)
    s.stop()
    assert f[1].t == pytest.approx(1 / 120 - 0.015, abs=1e-9)
    assert f[2].ready == pytest.approx(2 / 120 + 0.020)


class ListSource(Source):
    virtual = True  # ready = the arrival time, deterministic

    def __init__(self, grabs):
        self.grabs, self.info = list(grabs), {}

    def read(self):
        return self.grabs.pop(0) if self.grabs else None


def blank(h=240, w=320):
    return np.full((h, w), 30, np.uint8)


def test_a_frame_without_a_ball_is_a_frame_without_a_pixel(cam):
    s = VisionSensor(ListSource([Grab(blank(), 1.0, None, 0)]), cam)
    (f,) = drain(s, 1)
    assert f.px is None and f.d_px is None and f.t == f.ready == 1.0  # no driver stamp: the host's receive time, recorded
    assert s.report()["stamp"] == "host"


def test_a_dead_camera_is_an_error_not_a_ball_never_seen(cam):
    class Dying(Source):
        def read(self):
            raise OSError("USB device unplugged")
    s = VisionSensor(Dying(), cam)
    s.ended.wait(2)
    with pytest.raises(RuntimeError, match="camera stopped"):
        s.update()


def test_a_host_that_stops_polling_loses_the_oldest_frames_and_counts_them(cam):
    s = VisionSensor(ListSource([Grab(blank(), 1 + k / 120, None, k) for k in range(40)]), cam, queue_max=8)
    s.ended.wait(5)
    got = s.update()
    assert len(got) == 8 and s.report()["dropped_queue"] == 32 and got[-1].t > got[0].t


class Stepper(Source):
    """A live-like source: its own clock (`s`, advanced by each read), frames 1/120 apart, each captured 10 ms before it arrives."""
    def __init__(self):
        self.s, self.k, self.info = 0.0, 0, {}

    def now(self):
        return self.s

    def read(self):
        self.s += 1 / 120
        self.k += 1
        return Grab(blank(), self.s, self.s - 0.010, self.k - 1)


def pushed(s: VisionSensor, src: Stepper, k: int) -> list[Frame]:
    for _ in range(k):  # (the sensor's thread not started: each frame is processed here, in order)
        s._process(src.read())
    return s.update()


def test_a_host_clock_that_starts_over_is_followed_not_kept_on_the_old_anchor(cam):
    """A rebuilt plant restarts its time (host/live.py _assemble): the first anchor would put every frame in the old
    time, clamp it to the arrival and report a latency of 0."""
    src, host = Stepper(), {"shift": 50.0}
    s = VisionSensor(src, cam, clock=lambda: src.s + host["shift"], autostart=False)
    before = pushed(s, src, 5)
    host["shift"] = 3.0  # the new plant's t = 3 s while the camera's clock is far on
    after = pushed(s, src, 5)
    assert [f.ready - f.t for f in before + after] == pytest.approx([0.010] * 10)  # the driver stamp's age, either side
    assert after[0].t < before[-1].t and all(b.t > a.t for a, b in zip(after, after[1:]))
    assert s.report()["reanchored"] == 1


def test_a_paused_host_clock_costs_the_latency_nothing_when_it_runs_again(cam):
    src, host = Stepper(), {"shift": 50.0, "frozen": None}
    s = VisionSensor(src, cam, clock=lambda: host["frozen"] if host["frozen"] is not None else src.s + host["shift"], autostart=False)
    pushed(s, src, 3)
    host["frozen"] = src.s + host["shift"]  # Pause: the plant's time stands, the camera goes on (0.25 s: past JUMP_S)
    pushed(s, src, 30)
    host["shift"], host["frozen"] = host["frozen"] - src.s, None  # Resume where it stood
    after = pushed(s, src, 4)
    assert [f.ready - f.t for f in after] == pytest.approx([0.010] * 4)
    assert s.report()["reanchored"] == 0


def test_a_video_paced_by_a_clock_that_starts_over_does_not_wait_for_it_to_come_back(clip):
    polls = [0]

    def clock():
        polls[0] += 1
        return 100 + polls[0] * 1e-3 if polls[0] < 40 else (polls[0] - 39) * 1e-3  # starts over at 0 after 40 polls

    src, t0 = VideoSource(str(clip[0]), pace="clock", clock=clock), time.monotonic()
    grabs = [src.read() for _ in range(12)]
    src.close()
    assert time.monotonic() - t0 < 5.0  # not 100 s of the new clock
    assert all(g is not None for g in grabs)
    tail = [g.t_capture for g in grabs[-6:] if g is not None and g.t_capture is not None]
    assert np.diff(tail) == pytest.approx([1 / 120] * 5)  # the file's frame spacing, on the new clock


def test_the_report_can_be_read_while_the_thread_runs(cam):
    """Its statistics are deques the thread appends to: read without the lock, a copy raises 'deque mutated during iteration'."""
    s = VisionSensor(ListSource([Grab(blank(), 1 + k / 120, None, k) for k in range(400)]), cam)
    reports = 0
    while not s.ended.is_set():
        s.report()
        reports += 1
    assert reports > 0 and s.report()["frames"] == 400 and s.error is None


def test_idle_until_says_nothing_is_due_on_the_plants_clock(cam):
    s = VisionSensor(ListSource([]), cam)
    assert s.idle_until() == (float("inf"), float("inf"))


def test_stamp_map_never_puts_a_stamp_after_its_arrival():
    m = StampMap(window=10)
    for k, jitter in enumerate([0.012, 0.009, 0.015, 0.008, 0.020]):
        stamp = 100.0 + k / 120
        assert m(stamp, 5.0 + k / 120 + jitter) <= 5.0 + k / 120 + jitter + 1e-12


class FakeCap:
    """cv2.VideoCapture, by hand: answers each set() with what `modes` allows, frames with a driver stamp or none."""
    sets: list

    def __init__(self, index, modes=((1280, 960),), stamps=True, die_after=None):
        self.sets, self.size, self.modes, self.stamps, self.k, self.die_after = [], (640, 480), modes, stamps, 0, die_after

    def isOpened(self):
        return True

    def set(self, prop, v):
        self.sets.append((prop, v))
        if prop in (cv2.CAP_PROP_FRAME_WIDTH, cv2.CAP_PROP_FRAME_HEIGHT):
            w, h = self.size
            self.size = (int(v), h) if prop == cv2.CAP_PROP_FRAME_WIDTH else (w, int(v))
        return True

    def get(self, prop):
        return {cv2.CAP_PROP_FRAME_WIDTH: self.size[0] if self.size in self.modes else 640,
                cv2.CAP_PROP_FRAME_HEIGHT: self.size[1] if self.size in self.modes else 480,
                cv2.CAP_PROP_FPS: 120.0, cv2.CAP_PROP_FOURCC: float(cv2.VideoWriter.fourcc(*"MJPG")),
                cv2.CAP_PROP_POS_MSEC: 1000.0 + self.k * 1000 / 120 if self.stamps else 0.0}.get(prop, 0.0)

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
    assert props[cv2.CAP_PROP_FRAME_WIDTH] == 1280 and props[cv2.CAP_PROP_FRAME_HEIGHT] == 960 and props[cv2.CAP_PROP_FPS] == 120.0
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


def test_a_usb_camera_that_stops_delivering_is_an_error_at_the_next_update_not_a_ball_never_seen(monkeypatch, cam):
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


def test_the_camera_option_is_validated_at_start_up():
    assert cli.parse("sim") == ("sim", "") and cli.parse("usb:2") == ("usb", "2") and cli.parse("video:a b.avi") == ("video", "a b.avi")
    for bad in ("", "usb", "usb:x", "video:", "sim:1", "webcam"):
        with pytest.raises(ValueError, match="sim \\| usb"):
            cli.parse(bad)
    ap = argparse.ArgumentParser()
    cli.add_arguments(ap)
    o = cli.options(ap.parse_args(["--camera", "usb:0", "--cam-size", "640x480", "--cam-exposure-ms", "1.5"]))
    assert (o["width"], o["height"], o["exposure_ms"], o["fps"], o["fourcc"]) == (640, 480, 1.5, 120.0, "MJPG")


def test_threads_do_not_outlive_their_sensor(cam, clip):
    before = threading.active_count()
    s = VisionSensor(VideoSource(str(clip[0]), pace="clock", clock=lambda: 0.0), cam)  # waits on a clock that never moves
    time.sleep(0.05)
    s.stop()
    assert threading.active_count() <= before
