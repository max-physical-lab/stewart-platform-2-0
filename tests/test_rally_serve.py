"""The serve's estimate (docs/rally.md §4.12): the noise learned from the 4th sample, the rest state's exits on the noise as far as it
is known, and the way out by the gate restarting at the ball's own onset (host/restfit.py) — a hand's slide or a toss after a hold
is not read through the stationary frames before it."""

import json
from types import SimpleNamespace

import numpy as np
import pytest

from balance.ball import BALLS
from balance.camera import Camera
from balance.wall import Wall
from catching.machine import ASSETS
from host import restfit
from host.camtilt import G_MM
from host.flight import FlightSpec
from host.wallearn import Noise
from host.wallflight import WallFlight

BALL = BALLS["tennis"]
HOLD = 90  # frames


@pytest.fixture(scope="module")
def cam():
    return Camera(json.loads((ASSETS / "rig.json").read_text()))


def noisy(cam, path, n, seed, px):
    start_t, rng, I3, out = HOLD / 120, np.random.default_rng(seed), np.eye(3), []
    for k in range(n):
        t = k / 120
        q = path(t, start_t)
        u = cam.project(q, I3)
        d = cam.diameter(q, I3, BALL.radius * 1e3, u)
        out.append((SimpleNamespace(t=t, px=u + rng.normal(0, px, 2), d_px=d + rng.normal(0, px * 5 / 3)), q))
    return out


def flight(cam, learn=True):
    f = WallFlight(cam, BALL, lambda t: (-np.inf, 0.0), FlightSpec(px=0.6, d_px=0.6), Wall(distance=0.3, azimuth=270.0),
                   cam.center)  # (the host's guess: 0.6 px)
    f.rest_on = True
    f.adapt = True
    if learn:
        f.noise = Noise((0.6, 0.6))
    return f


def starts(cam):
    return cam.center + [10.0, -5.0, cam.plate_top + 600.0]


def slide(cam, v):
    return lambda t, t0: starts(cam) + [v * max(t - t0, 0.0), 0.0, 0.0]


def toss(cam, v):
    return lambda t, t0: starts(cam) + [0.0, 0.0, v * max(t - t0, 0.0) - 0.5 * G_MM * max(t - t0, 0.0) ** 2]


def after_exit(cam, path, seed, px, at=(0, 4)):
    """(vz error, σ_vz) of the filter at the frames `at` after the rest's exit, a ball held HOLD frames then slid or tossed."""
    f, left, out = flight(cam), None, []
    for k, (fm, _) in enumerate(noisy(cam, path, HOLD + 60, seed, px)):
        f.frame(fm, np.eye(3))
        if left is None and not f.rest and k > 0:
            left = k
        if left is not None and k - left in at:
            e = f.at(fm.t)
            vt = (path(fm.t + 1e-4, HOLD / 120) - path(fm.t - 1e-4, HOLD / 120))[2] / 2e-4
            out.append((float(e["vel"][2] - vt), float(e["sigma_vz"])))
    return left, out


@pytest.mark.parametrize("name,make", [("slide 300 mm/s", lambda c: slide(c, 300.0)), ("toss 2 m/s", lambda c: toss(c, 2000.0))])
def test_a_ball_moved_after_a_hold_restarts_on_its_onset_with_a_spread_that_covers_its_error(cam, name, make):
    """Restarted on the window's stationary frames (flown through the model's gravity), a slide at 300 mm/s read v_z ≈ −1300 with
    σ_vz 70 and a toss up at 2 m/s −900…−2200 (NIS 6–9 at the exit, the planner's gate passed): restarted on the change point the
    spread is the frames' own (rms NIS < 4 at the exit, < 5 four frames on; the old restart 6.1/7.7 and 9.3/9.0)."""
    nis, kept = {0: [], 4: []}, 0
    for seed in range(1, 11):
        left, rows = after_exit(cam, make(cam), seed, px=1.0)
        assert left is not None  # (the move is found)
        if left < HOLD:  # (the rest's own false alarm, ~1 % of holds a second at 1 px: a hold that ended early is not this test)
            continue
        kept += 1
        for j, (err, sig) in zip((0, 4), rows):
            nis[j].append(err / sig)
    assert kept >= 8
    assert np.sqrt(np.mean(np.square(nis[0]))) < 4.0, nis[0]
    assert np.sqrt(np.mean(np.square(nis[4]))) < 5.0, nis[4]


def test_the_change_point_of_a_hold_then_a_slide_is_the_slide_and_a_ball_moving_from_the_start_keeps_all_its_frames(cam):
    rng, n = np.random.default_rng(3), 24
    t = np.arange(n) / 120
    R = np.tile(np.diag([4.0, 4.0, 100.0]), (n, 1, 1))

    def pts(x):
        return x + rng.normal(0, 1, (n, 3)) * np.sqrt(np.diag(R[0]))

    z = np.zeros((n, 3))
    z[12:, 0] = 300.0 * (t[12:] - t[12])  # still for 12 frames, then 300 mm/s along x
    onset = restfit.motion_onset(t, pts(z), R, G_MM)
    assert abs(onset - 12) <= 3, onset
    fall = np.stack([np.zeros(n), np.zeros(n), -0.5 * G_MM * t * t - 400.0 * t], 1)  # (seen already falling at 0.4 m/s)
    assert restfit.motion_onset(t, pts(fall), R, G_MM) == 0
    assert restfit.motion_onset(t[:3], pts(fall)[:3], R[:3], G_MM) == 0  # (too few frames: all of them)


def test_the_noise_is_ready_when_both_its_channels_are_and_the_nis_waits_for_it(cam):
    """The pixel's samples come two a frame, the diameter's one: ready on the pixel's alone it came ~20 frames in with the diameter's
    still the host's guess (0.6 px against 3.3 at 2 px), and the NIS read every frame far off, grew P ×10 and swung a serve's v_z
    by ±500 mm/s just before its strike was planned. Ready now when the diameter's 40 are in; a serve's fall (~42 frames
    at 120 fps) at 2 px inflates nothing before that."""
    rng, nz, key = np.random.default_rng(1), Noise((0.6, 0.6)), (0, 0, 0, False)
    ready = []
    for k in range(60):
        nz.frame(k / 120, 400.0 + rng.normal(0, 2.0, 2) + [0.0, 0.5 * k], 60.0 + rng.normal(0, 3.3), key)
        ready.append((len(nz.s_px), len(nz.s_d), nz.ready))
    first = next(i for i, r in enumerate(ready) if r[2])
    assert ready[first - 1][0] >= nz.n_min > ready[first - 1][1]  # (the pixel's were there, the diameter's not)
    assert first >= 40
    f = flight(cam)
    f.noise = Noise((0.6, 0.6))
    start = cam.center + [10.0, -5.0, cam.plate_top + 600.0]
    for fm, _ in noisy(cam, lambda t, t0: start + [0, 0, -0.5 * G_MM * t * t], 40, 3, 2.0):
        f.frame(fm, np.eye(3))
    assert f.inflated == 0 and not f.noise.ready


def test_a_frame_the_rest_cannot_invert_leaves_the_filter_on_its_own_not_stuck_at_rest(cam):
    f = flight(cam)
    fm = noisy(cam, lambda t, t0: starts(cam), 1, 1, 1.0)[0][0]
    f._parts = None  # pyright: ignore[reportAttributeAccessIssue] (no `_measure` made this frame's parts)
    f._apply_point(0.0, np.asarray(starts(cam), float), np.zeros((3, 3)))  # (a singular covariance)
    assert f.x is not None and not f.rest
    assert f.rest_stats["fault"] == 1 and len(f.faults) == 1
    f.frame(fm, np.eye(3))  # (and the next frame is the filter's)
    assert not f.rest
