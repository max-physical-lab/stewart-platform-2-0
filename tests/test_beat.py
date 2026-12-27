"""The even beat of a camera whose frames come in at the ends of USB transfers (hw/beat.py), on the wire's own arithmetic, in the simulated camera and in the real one's source."""

from __future__ import annotations

import cv2
import numpy as np
import pytest

from hw.beat import WIRE_S, Beat
from hw.camera import ball_stream
from plant.plant import Plant
from plant.sensor import Sensor
from tests.test_vision_usb import FakeCap
from vision import uvc
from vision.source import UsbSource

FPS = 120.06  # what the camera on the bench gives (REAL, 12-26): the host is told 120
KNOWN = 130  # frames: a second of them, and the phase is known


def arrivals(n: int, phase: float = 0.0031) -> tuple[np.ndarray, np.ndarray]:
    """(when each frame was ready, when the wire brought it), s."""
    ready = 100.0 + phase + np.arange(n) / FPS
    return ready, np.ceil(ready / WIRE_S) * WIRE_S


def off_ms(ready: np.ndarray, came: np.ndarray, beat: Beat | None = None) -> np.ndarray:
    """How far each time the host is told is from an even one, ms: less the mean, which the measured latency holds."""
    b = beat or Beat(120.0)
    d = 1e3 * (np.array([b(t) for t in came]) - ready)
    return d - WIRE_S * 500


@pytest.mark.parametrize("phase", [0.0, 0.0013, 0.0042, 0.0079])
def test_the_times_told_are_even_and_keep_the_mean_of_the_arrivals(phase: float) -> None:
    ready, came = arrivals(1200, phase)
    assert np.ptp(1e3 * (came - ready)) > 7.5  # the wire's rounding, as it is
    d = off_ms(ready, came)[KNOWN:]
    assert np.ptp(d) < 0.6 and abs(d.mean()) < 0.5, (np.ptp(d), d.mean())


def test_frames_that_a_busy_machine_hands_over_late_are_not_taken_for_lost_ones() -> None:
    """As on REAL, 12-27: 1.5 ms after the transfer on the mean, now and then 5 and more; and once it stands still for 40 ms."""
    ready, came = arrivals(12000)
    late = np.maximum.accumulate(came + np.random.default_rng(0).gamma(1.5, 0.001, len(came)))
    assert np.mean(abs(off_ms(ready, late)[KNOWN:] - 1.5) > 4) < 0.001
    ready, came = arrivals(1200)
    came[600:605] = came[605]
    d = off_ms(ready, came)[KNOWN:]
    assert abs(d[: 600 - KNOWN]).max() < 0.7 and abs(d[606 - KNOWN :]).max() < 0.7


@pytest.mark.parametrize("lost", range(400, 424))
def test_a_lost_frame_moves_the_count_wherever_the_beat_stands(lost: int) -> None:
    ready, came = arrivals(1200)
    keep = np.arange(1200) != lost
    d = off_ms(ready[keep], came[keep])
    assert abs(d[lost + 26 :]).max() < 1.0 and abs(d[KNOWN:lost]).max() < 0.7
    assert abs(d).max() < 9.0  # never more than the frame itself


def test_one_late_frame_moves_nothing_and_a_new_stream_is_counted_anew() -> None:
    ready, came = arrivals(1200)
    came[600] += 0.004
    assert abs(off_ms(ready, came)[KNOWN:]).max() < 0.7
    beat = Beat(120.0)
    off_ms(ready, came, beat)
    assert beat(came[-1] + 5.0) == came[-1] + 5.0


def test_a_stream_read_only_now_and_then_is_told_as_it_comes_and_leaves_no_mark_on_the_next() -> None:
    ready, came = arrivals(1200)
    beat = Beat(120.0)
    for t in came[:400:16]:  # (camd at idle: 7.5 reads a second)
        assert beat(t) == t
    assert abs(off_ms(ready[400:], came[400:], beat)[KNOWN:]).max() < 0.7


def test_the_simulated_camera_brings_its_frames_by_the_wire_and_the_host_is_told_even_times() -> None:
    p = Plant("tennis")
    p.place_ball((0, 0))
    s = Sensor(p, ball_stream(120.0))
    told, ready, true = [], [], []
    for k in range(400):
        true.append(k / 120.0 + 0.0011)
        r, t = s._told(true[-1])
        told.append(t)
        ready.append(r)
    assert set(np.round(np.diff(ready) * 1e3)) == {8.0, 16.0}
    assert np.mean(np.subtract(ready, true)) == pytest.approx(ball_stream(120.0).latency, abs=3e-4)
    assert np.ptp(np.subtract(told, true)[KNOWN:]) < 6e-4


def test_the_real_cameras_frames_are_even_once_its_stream_has_been_looked_at(monkeypatch: pytest.MonkeyPatch) -> None:
    ready, came = arrivals(600)
    ticks = iter(came)
    monkeypatch.setattr(cv2, "VideoCapture", lambda i: FakeCap(i, stamps=False))
    monkeypatch.setattr(uvc.sys, "platform", "darwin")
    src = uvc.open_source(lambda _e, fps: UsbSource(0, fps=fps, clock=lambda: next(ticks)), None, None, 120.0)
    n = src.index  # read by the look, as they came
    t = np.array([src.read(lambda: False).t_recv for _ in range(600 - n)])
    d = 1e3 * (t - ready[n:])[KNOWN:]
    assert n > 10 and np.ptp(d) < 0.6, (n, np.ptp(d))
