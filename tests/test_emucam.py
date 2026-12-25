"""The emulator's camera (host/emu/camwire.py, host/emu/emulator.py --camera-fd) end to end, its emulator half: a booted emulator
(on at pose 0, holding) with an even ball set down at (20, 0) mm writes the sim camera's frames to a pipe at the camera's
rate, each pixel back-projecting to where the ball really is, each frame's ready its latency after the exposure (the
plant's clock). The emulator loads the simulator (lane n = 2)."""

import json
import math
import os
import time

import numpy as np
import pytest

from hw.ball import BALLS, BENCH
from hw.camera import Camera
from plant.plant import ASSETS
from hw.camera import CameraSpec, ball_stream
from host.emu.camwire import TRUTH
from host.emu.process import launch
from tests.emufix import SCALE

SPAN = 2.0  # plant s of frames measured, after SETTLE
SETTLE = 0.5  # plant s for the set-down ball to come to rest


@pytest.fixture(scope="module")
def rows():
    r, w = os.pipe()
    emu = launch("tennis:relief=0", booted=True, seed=3, timescale=SCALE, camera_fd=w, camera_truth=True)
    os.close(w)
    try:
        emu.ball("drop", xy=[20, 0], height=0, v=[0, 0])  # (set down: no height, no speed)
        buf, out, end = b"", [], time.monotonic() + 30 + (SETTLE + SPAN) / SCALE
        while time.monotonic() < end:
            buf += os.read(r, 4096)
            n = len(buf) // TRUTH.size
            out += [TRUTH.unpack(buf[i * TRUTH.size : (i + 1) * TRUTH.size]) for i in range(n)]
            buf = buf[n * TRUTH.size :]
            seen = [x for x in out if not math.isnan(x[2])]
            if seen and seen[-1][0] - seen[0][0] >= SETTLE + SPAN:
                break
    finally:
        emu.close()
        os.close(r)
    a = np.array(out)
    seen = a[~np.isnan(a[:, 2])]
    assert len(seen), f"no frame saw the ball ({len(a)} rows)"
    return seen[seen[:, 0] >= seen[0, 0] + SETTLE]


def test_frames_at_the_cameras_rate(rows):
    t = rows[:, 0]
    fps = (len(t) - 1) / (t[-1] - t[0])
    assert abs(fps - CameraSpec().fps) <= 2.0, fps


def test_pixels_back_project_to_the_true_ball(rows):
    rig = json.loads((ASSETS / "rig.json").read_text())
    cam, r_mm = Camera(rig), BALLS[BENCH].radius_mm  # (the emulator's ball is as large)
    # the plate level at home: its origin at the camera model's center (world, as host.belief gives it; tests/test_balance_sensing.py)
    err = [np.hypot(*(cam.backproject(np.array(x[2:4]), np.eye(3), cam.center, r_mm)[:2] - x[5:7])) for x in rows]
    assert np.median(err) <= 1.0, (np.median(err), max(err))
    assert abs(float(np.median(rows[:, 5])) - 20.0) < 3.0 and abs(float(np.median(rows[:, 6]))) < 3.0  # it stayed put


def test_ready_is_the_latency_after_the_exposure(rows):
    """A row's ready is the model's (exposure + ball_stream's latency, to the end of a wire's transfer); when the host has it (+ up to a chunk, the clock's
    mapping) is the host half's measure (tests/test_real_camera_fault_emu.py)."""
    lat = rows[:, 1] - rows[:, 0]
    spec = ball_stream()
    np.testing.assert_allclose(lat, spec.latency, atol=spec.wire)
    transfers = np.diff(rows[:, 1]) / spec.wire
    np.testing.assert_allclose(transfers, np.round(transfers), atol=1e-3)
