"""The real camera as the host's sensor: the Frame contract, replay of a recorded video, a dead camera, a host clock that
restarts or pauses, the report read under load, and the `--camera` option (the USB capture: tests/test_vision_usb.py)."""

from itertools import accumulate, pairwise
import argparse
import dataclasses
import threading
import time
from typing import Any, cast

import cv2
import numpy as np
import pytest

from control.ballgate import R_MM, V_MAX
from hw.camera import Frame
from vision import cli, synth
from vision.detect import Detection
from vision.sensor import CHECK_S, CONFIRM, GONE, HOLD, NEAR_D, VisionSensor
from vision.source import Grab, Source, VideoSource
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


def test_all_that_is_counted_of_a_frame_is_written_at_once(cam, clip):
    """camd's record of a second (vision/camd_seconds.py) takes the last n gaps for the last n frames: read while one was worked on, it lost a hole."""
    seen = []

    def probe(*_):
        r = s.report()
        seen.append((r["frames"], len(s.period), len(s.ms), len(s.cpu_ms), len(s.lat)))

    s = VisionSensor(VideoSource(str(clip[0])), cam, probe=probe, autostart=False)
    s.start()
    assert len(drain(s, 12)) == 12
    s.stop()
    assert seen == [(k, max(k - 1, 0), k, k, k) for k in range(12)]


def test_replay_gives_frames_with_the_documented_fields_and_units(cam, clip):
    path, truth = clip
    s = VisionSensor(VideoSource(str(path)), cam)
    frames = drain(s, 12)
    s.stop()
    assert len(frames) == 12
    assert [f.t for f in frames] == pytest.approx([k / 120 for k in range(12)], abs=1e-9)  # the file's clock
    assert all(f.px is None for f in frames[: CONFIRM - 1])  # not told before it has been there CONFIRM frames
    for f, (px, d) in zip(frames[CONFIRM - 1 :], truth[CONFIRM - 1 :], strict=True):
        assert type(f) is Frame and dataclasses.fields(f) == dataclasses.fields(Frame)
        assert f.ready == pytest.approx(f.t + 0.020)  # the source's declared latency, virtual
        assert f.px is not None and f.px.shape == (2,) and f.d_px is not None
        assert np.hypot(*(f.px - px)) < 1.0  # JPEG on top of the model's pixel noise
        assert abs(f.d_px - d) < 2.5
        assert np.isnan(f.truth).all() and f.xy is None  # no truth on a real machine; the host fills xy
    r = s.report()
    assert r["frames"] == 12 and r["found"] == r["track"] == 12 - (CONFIRM - 1) and r["dropped_queue"] == 0
    assert r["stamp"] == "driver" and r["detect_ms"]["mean"] > 0


def test_replay_is_deterministic(cam, clip):
    def run():
        s = VisionSensor(VideoSource(str(clip[0])), cam)
        out = drain(s, 12)
        s.stop()
        return [(f.t, f.ready, *(f.px if f.px is not None else ()), f.d_px) for f in out]

    assert run() == run()


class Lamp:
    """A detector with a lamp of the room at (200, 100) px and, behind it in the queue, the ball at (60, 60)."""

    def detect(self, gray, prior=None, decoys=None, spots=()):
        lamp_left_out = any((u, v) == (200.0, 100.0) for u, v, *_ in spots)
        px = np.array((60.0, 60.0) if lamp_left_out else (200.0, 100.0))
        return Detection(px, 40.0, 0.9, px, (40.0, 40.0), 64, 64, 10.0, 0.2, "acquire")


class Gone:
    """The room no longer shows the lamp: only the ball at (60, 60)."""

    def detect(self, gray, prior=None, decoys=None, spots=()):
        px = np.array((60.0, 60.0))
        return Detection(px, 40.0, 0.9, px, (40.0, 40.0), 64, 64, 10.0, 0.2, "acquire")


@pytest.mark.parametrize("detector, kept", [(Lamp, True), (Gone, False)])
def test_a_spot_the_host_names_is_left_out_and_forgotten_once_its_outline_is_gone(cam, detector, kept):
    """#630, #638: the lamp stays a spot while it shines; a spot with no outline for GONE looks is forgotten."""
    n = int((GONE + 2) * CHECK_S / 0.04)
    s = VisionSensor(
        ListSource([Grab(blank(), 1.0 + 0.04 * k, None, k) for k in range(n)]),
        cam,
        cast(Any, detector()),
        queue_max=n,
        autostart=False,
    )
    s.spot((200.0, 100.0), 40.0)
    s.start()
    frames = drain(s, n)
    s.stop()
    assert len(frames) == n and frames[-1].px is not None and frames[-1].px.tolist() == [60.0, 60.0]
    assert s.spots == (((200.0, 100.0, 40.0),) if kept else ())


class Counting(Gone):
    """Gone, counting the looks at the spot (the detector asked with the spot as its prior)."""

    looks = 0

    def detect(self, gray, prior=None, decoys=None, spots=()):
        if prior is not None and tuple(prior) == (200.0, 100.0, 40.0):
            self.looks += 1
        return super().detect(gray, prior, decoys, spots)


def test_a_spot_is_forgotten_at_exactly_its_gone_th_look_without_an_outline(cam):
    """The edge of `misses >= GONE`: after GONE looks with no outline it is gone, after one fewer it stays (a later forget would pass the
    five-second run of the test above)."""
    seen_counts = set()
    for n in range(1, 21):
        det = Counting()
        s = VisionSensor(
            ListSource([Grab(blank(), 1.0 + 0.25 * k, None, k) for k in range(n)]),
            cam,
            cast(Any, det),
            queue_max=n,
            autostart=False,
        )
        s.spot((200.0, 100.0), 40.0)
        s.start()
        drain(s, n)
        s.stop()
        assert (s.spots == ()) == (det.looks >= GONE), (n, det.looks)
        seen_counts.add(det.looks)
    assert {GONE - 1, GONE} <= seen_counts  # (the runs reach both sides of the edge)


def test_a_spot_pushed_out_takes_its_miss_count_with_it(cam):
    """#666: the counts of spots no longer kept were never deleted."""
    s = VisionSensor(ListSource([Grab(blank(), 1.0, None, 0)]), cam, cast(Any, Gone()), queue_max=1, autostart=False)
    s.spot((200.0, 100.0), 40.0)
    s.misses[(1.0, 1.0, 1.0)] = 2  # (a spot that is in `spots` no longer)
    s.start()
    drain(s, 1)
    s.stop()
    assert set(s.misses) <= set(s.spots)


class Seen:
    """A detector that answers from a script, one entry a frame: a pixel, or None."""

    def __init__(self, script):
        self.script = list(script)

    def detect(self, gray, prior=None, decoys=None, spots=()):
        u = self.script.pop(0)
        if u is None:
            return None
        px = np.array((u, 60.0))
        return Detection(px, 40.0, 0.9, px, (40.0, 40.0), 64, 64, 10.0, 0.2, "acquire")


@pytest.mark.parametrize(
    "script, told",
    [
        ((60.0, 62.0, 64.0), (False, True, True)),  # one ball, moving: told from the second frame
        ((60.0, 200.0, 90.0, 250.0, 20.0), (False,) * 5),  # an outline here and there is never a ball
        ((60.0, None, 61.0), (False, False, True)),  # a frame missed (under MAX_GAP) does not start over
        (
            (60.0, 61.0, 200.0, 62.0, None, 63.0),
            (False, True, False, True, False, True),
        ),  # the ball just told is told at once
    ],
)
def test_a_ball_is_told_only_once_it_has_been_there_frames_in_a_row(cam, script, told):
    n = len(script)
    s = VisionSensor(
        ListSource([Grab(blank(), 1 + k / 120, None, k) for k in range(n)]),
        cam,
        cast(Any, Seen(script)),
        queue_max=n,
        autostart=False,
    )
    s.start()
    frames = drain(s, n)
    s.stop()
    assert tuple(f.px is not None for f in frames) == told


class Asked(Seen):
    """Seen, keeping the prior each frame came with: None is a search of the whole picture."""

    def __init__(self, script):
        super().__init__(script)
        self.priors = []

    def detect(self, gray, prior=None, decoys=None, spots=()):
        self.priors.append(prior)
        return super().detect(gray, prior, decoys, spots)


FRAME = 1 / 120  # s


@pytest.mark.parametrize(
    "gaps, script, searched, told",
    [
        ((0.2, 0.2, 0.2), (60.0, 62.0, 64.0, 66.0), (0,), (1, 2, 3)),  # every frame slow: followed, and told
        ((FRAME, 0.1, FRAME), (60.0, 65.0, 125.0, 130.0), (0,), (1, 2, 3)),  # one slow frame: followed all the way
        ((FRAME, HOLD + 0.1, FRAME), (60.0, 61.0, 61.0, 61.0), (0,), (1, 3)),  # too late to confirm: told a frame later
        ((FRAME, HOLD + 0.1, FRAME), (60.0,) * 4, (0,), (1, 3)),  # and so with a ball at rest
        ((FRAME,) * 10, (60.0, 61.0, *(None,) * 8, 71.0), (0, 9, 10), (1, 10)),  # frames without it for 67 ms: gone
    ],
)
def test_a_slow_frame_does_not_lose_the_ball(cam, gaps, script, searched, told):
    """12-24, 22:33: one frame 63 ms after the last dropped the track; each search then took over 60 ms, so the frame after it was a search
    again, and a ball in plain view was told of on no frame for 30 s. A ball is lost by the frames that miss it, not by the time between two."""
    n, detector = len(script), Asked(script)
    s = VisionSensor(
        ListSource([Grab(blank(), 1 + t, None, k) for k, t in enumerate(accumulate(gaps, initial=0.0))]),
        cam,
        cast(Any, detector),
        queue_max=n,
        autostart=False,
    )
    s.start()
    frames = drain(s, n)
    s.stop()
    assert tuple(k for k, prior in enumerate(detector.priors) if prior is None) == searched
    assert tuple(k for k, f in enumerate(frames) if f.px is not None) == told


class Rolling(Source):
    """A camera and its detector on a slow machine: a ball rolling at `px_s` from the first frame on, a search that takes `search_s` and a track
    that takes a tenth of it (one that does not find the ball where it was sent searches too). The next frame is the one there when it is done."""

    virtual = True

    def __init__(self, px_s: float, search_s: float, n: int):
        self.px_s, self.search_s, self.left, self.t, self.info = px_s, search_s, n, 1.0, {}

    def read(self, want=None):
        self.left -= 1
        return Grab(blank(), self.t, None, 0) if self.left >= 0 else None

    def detect(self, gray, prior=None, decoys=None, spots=()):
        px = np.array((60.0 + self.px_s * (self.t - 1.0), 60.0))
        tracked = prior is not None and abs(px[0] - prior[0]) <= 0.3 * 40.0
        self.t += self.search_s * (0.1 if tracked else 1.0 if prior is None else 1.1)
        return Detection(px, 40.0, 0.9, px, (40.0, 40.0), 64, 64, 10.0, 0.2, "track" if tracked else "acquire")


@pytest.mark.parametrize("search_s", [0.065, 0.1, 0.19, 0.4, 0.846])
@pytest.mark.parametrize("px_s", [0.0, 40.0, 80.0, 160.0, 320.0])
def test_a_rolling_ball_is_told_however_long_a_search_takes(cam, search_s, px_s):
    """#1939: a ball that rolled half its diameter (20 px here) during one search was taken for another one, its speed never learned, and
    every frame was a search. The longest search of trial zd took 846 ms."""
    n = 9
    rolling = Rolling(px_s, search_s, n)
    s = VisionSensor(rolling, cam, cast(Any, rolling), queue_max=n, autostart=False)
    s.start()
    frames = drain(s, n)
    s.stop()
    told = [f.px is not None for f in frames]
    assert all(told[4:]), (
        told
    )  # (two searches for the line, a third frame on it, and one more where they are over HOLD apart)


def test_a_camera_gap_does_not_carry_the_ball_s_size_on_without_bound(cam):
    """A size that changes by a pixel a frame is told on over the gap by the gap's length in frames: a detector asked for a ball of 38000 px dies of
    it, and the camera with it, so the size looked for stays one that the next sighting could still have (`_same`)."""

    class Coming(Asked):
        def __init__(self, sizes):
            super().__init__((60.0,) * len(sizes))
            self.sizes = list(sizes)

        def detect(self, gray, prior=None, decoys=None, spots=()):
            det = super().detect(gray, prior, decoys, spots)
            assert det is not None
            return dataclasses.replace(det, d_px=self.sizes.pop(0))

    def asked(sizes):
        det = Coming(sizes)
        times = (1.0, 1.0 + FRAME, 1.0 + FRAME + 600.0)
        s = VisionSensor(
            ListSource([Grab(blank(), t, None, k) for k, t in enumerate(times)]),
            cam,
            cast(Any, det),
            queue_max=3,
            autostart=False,
        )
        s.start()
        drain(s, 3)
        s.stop()
        return det.priors[2]

    assert asked((40.0, 42.0, 42.0)) == pytest.approx((60.0, 60.0, 42.0 * NEAR_D))
    assert asked((42.0, 40.0, 40.0)) == pytest.approx((60.0, 60.0, 40.0 / NEAR_D))


@pytest.mark.parametrize("gap", [FRAME, 0.1, 0.4])
def test_outlines_on_no_line_are_never_a_ball_however_slow_the_frames(cam, gap):
    script = (60.0, 200.0, 90.0, 250.0, 20.0, 150.0, 60.0, 110.0)
    s = VisionSensor(
        ListSource([Grab(blank(), 1 + gap * k, None, k) for k in range(len(script))]),
        cam,
        cast(Any, Seen(script)),
        queue_max=len(script),
        autostart=False,
    )
    s.start()
    frames = drain(s, len(script))
    s.stop()
    assert [f.px for f in frames] == [None] * len(script)


def test_a_second_outline_no_ball_could_have_reached_or_of_another_size_gives_no_line(cam):
    """The line the next frame must lie on is only that of two sightings one ball can have made."""

    class Two(Asked):
        def __init__(self, script, sizes):
            super().__init__(script)
            self.sizes = list(sizes)

        def detect(self, gray, prior=None, decoys=None, spots=()):
            det = super().detect(gray, prior, decoys, spots)
            assert det is not None
            return dataclasses.replace(det, d_px=self.sizes.pop(0))

    def third_prior(gap, second_u, second_d):
        det = Two((60.0, second_u, 60.0), (40.0, second_d, 40.0))
        grabs = [Grab(blank(), 1 + gap * k, None, k) for k in range(3)]
        s = VisionSensor(ListSource(grabs), cam, cast(Any, det), queue_max=3, autostart=False)
        s.start()
        drain(s, 3)
        s.stop()
        return det.priors[2]

    far = V_MAX * FRAME * 40.0 / (2 * R_MM[0])  # px: the smallest ball at its fastest, 40 px across
    assert third_prior(FRAME, 60.0 + far - 1, 40.0) == pytest.approx((60.0 + 2 * (far - 1), 60.0, 40.0))
    assert third_prior(FRAME, 60.0 + far + 1, 40.0) == pytest.approx((60.0 + far + 1, 60.0, 40.0))
    assert third_prior(0.1, 100.0, 50.0) == pytest.approx((140.0, 60.0, 60.0))
    assert third_prior(0.1, 100.0, 60.0) == pytest.approx((100.0, 60.0, 60.0))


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

    def read(self, want=None):
        return self.grabs.pop(0) if self.grabs else None


def blank(h=240, w=320):
    return np.full((h, w), 30, np.uint8)


def test_a_frame_without_a_ball_is_a_frame_without_a_pixel(cam):
    s = VisionSensor(ListSource([Grab(blank(), 1.0, None, 0)]), cam)
    (f,) = drain(s, 1)
    assert (
        f.px is None and f.d_px is None and f.t == f.ready == 1.0
    )  # no driver stamp: the host's receive time, recorded
    assert s.report()["stamp"] == "host"


def test_a_dead_camera_is_an_error_not_a_ball_never_seen(cam):
    class Dying(Source):
        def read(self, want=None):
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

    def read(self, want=None):
        self.s += 1 / 120
        self.k += 1
        return Grab(blank(), self.s, self.s - 0.010, self.k - 1)


def pushed(s: VisionSensor, src: Stepper, k: int) -> list[Frame]:
    for _ in range(k):  # (the sensor's thread not started: each frame is processed here, in order)
        s._process(src.read())
    return s.update()


def test_a_host_clock_that_starts_over_is_followed_not_kept_on_the_old_anchor(cam):
    """A rebuilt plant restarts its time (host/session/siminproc.py assemble): the first anchor would put every frame in the old
    time, clamp it to the arrival and report a latency of 0."""
    src, host = Stepper(), {"shift": 50.0}
    s = VisionSensor(src, cam, clock=lambda: src.s + host["shift"], autostart=False)
    before = pushed(s, src, 5)
    host["shift"] = 3.0  # the new plant's t = 3 s while the camera's clock is far on
    after = pushed(s, src, 5)
    assert [f.ready - f.t for f in before + after] == pytest.approx([0.010] * 10)  # the driver stamp's age, either side
    assert after[0].t < before[-1].t and all(b.t > a.t for a, b in pairwise(after))
    assert s.report()["reanchored"] == 1


def test_a_paused_host_clock_costs_the_latency_nothing_when_it_runs_again(cam):
    src, host = Stepper(), {"shift": 50.0, "frozen": None}
    s = VisionSensor(
        src, cam, clock=lambda: host["frozen"] if host["frozen"] is not None else src.s + host["shift"], autostart=False
    )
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


def test_the_camera_option_is_validated_at_start_up():
    assert cli.parse("usb:2") == ("usb", "2") and cli.parse("video:a b.avi") == ("video", "a b.avi")
    for bad in ("", "usb", "usb:x", "video:", "sim", "webcam"):
        with pytest.raises(ValueError, match="usb:<index>"):
            cli.parse(bad)
    ap = argparse.ArgumentParser()
    cli.add_arguments(ap)
    o = cli.options(ap.parse_args(["--camera", "usb:0", "--cam-size", "640x480", "--cam-exposure-ms", "1.5"]))
    assert (o["width"], o["height"], o["exposure_ms"], o["fps"], o["fourcc"]) == (640, 480, 1.5, 120.0, "MJPG")


def test_a_fast_ball_is_read_in_the_middle_of_its_smear_once_its_speed_is_known(cam):
    """#2063 through the sensor: at 120 fps a ball smeared 16 px by a 4 ms exposure is searched, then tracked;
    from the third frame the sensor tells the detector the smear its last two places imply, and the place is
    the middle of the smear, not either side of it."""
    from vision.detect import Detector, DetectorSpec

    radius, expo, rate = 33.5, 0.004, 120.0
    R, x = synth.level_plate(cam)
    ball0 = x + np.array([-70.0, 50.0, cam.plate_top + radius])
    px0, d0 = synth.truth(cam, R, ball0, radius)
    toward = np.array([cam.cx, cam.cy]) - px0
    axis = toward / np.hypot(*toward)
    dirw = cam.right * axis[0] - cam.up * axis[1]  # (image v down is -up)
    v = dirw * (16.0 / expo / (d0 / (2 * radius)))
    im = synth.Imaging(
        markers=False,
        glare=False,
        ball_albedo=0.6,
        ambient=0.95,
        read_noise=1.6,
        shot_gain=0.0,
        sharpen=1.05,
        exposure=expo,
    )
    grabs, truth = [], []
    for k in range(6):
        ball = ball0 + v * (k / rate)
        px, _ = synth.truth(cam, R, ball, radius)
        truth.append(px)
        grabs.append(
            Grab(synth.render(cam, R, x, ball, radius, im, np.random.default_rng(k), velocity=v), 1 + k / rate, None, k)
        )
    det = Detector(DetectorSpec(**cli.ball_gate(cam, radius)), cam.f, (cam.cx, cam.cy))
    s = VisionSensor(ListSource(grabs), cam, det, exposure_s=expo)
    frames = drain(s, 6)
    s.stop()
    assert len(frames) == 6
    for f, px in zip(frames[3:], truth[3:], strict=True):
        assert f.px is not None and np.hypot(*(f.px - px)) < 0.75, (f.px, px)


def test_threads_do_not_outlive_their_sensor(cam, clip):
    before = threading.active_count()
    s = VisionSensor(
        VideoSource(str(clip[0]), pace="clock", clock=lambda: 0.0), cam
    )  # waits on a clock that never moves
    time.sleep(0.05)
    s.stop()
    assert threading.active_count() <= before
