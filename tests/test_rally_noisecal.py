"""The camera's noise before the 4th differences have it (docs/rally.md §4.13): the early estimate (3rd differences), the rest state that
waits for it and re-makes its frames with it, and the fall exit that tests a drop from the first sighting."""

from types import SimpleNamespace

import numpy as np
import pytest

from host.camtilt import G_MM
from rally.svprobe import prime
from host.wallearn import EARLY_D, EARLY_PX, Noise
from host.wallrest import EARLY_SCALE
from tests.test_rally_serve import flight, noisy, starts


@pytest.fixture(scope="module")
def cam():
    import json

    from balance.camera import Camera
    from catching.machine import ASSETS

    return Camera(json.loads((ASSETS / "rig.json").read_text()))


def hold_then_drop(cam):
    return lambda t, t0: starts(cam) + [0.0, 0.0, -0.5 * G_MM * max(t - t0, 0.0) ** 2]


def dropped_at_first_sight(cam):
    return lambda t, _t0: starts(cam) + [0.0, 0.0, -0.5 * G_MM * t * t]


def frames(cam, path, n, seed, px):
    return [fm for fm, _ in noisy(cam, path, n, seed, px)]


def test_the_early_noise_is_the_third_differences_and_only_where_asked(cam):
    fs = frames(cam, hold_then_drop(cam), 14, 1, 2.0)  # a ball at rest, 2 px (the diameter's ×5/3)
    for early, px_seen, rest_seen in ((0, 0.6, 0.6), (1, 0.6, None), (2, None, None)):
        nz = Noise((0.6, 0.6), early=early)
        for fm in fs:
            nz.frame(fm.t, fm.px, fm.d_px, 0)
        assert nz.ready is False
        if px_seen is not None:
            assert nz.px == px_seen and nz.d_px == 0.6
        else:
            assert 1.0 < nz.px < 3.5 and 1.5 < nz.d_px < 6.0, (nz.px, nz.d_px)  # (2 and 3.3 px true, ±30 % at ~12 frames)
        if rest_seen is None:
            px, d = nz.for_frame(True)
            assert 1.0 < px < 3.5 and 1.5 < d < 6.0
        else:
            assert nz.for_frame(True) == (0.6, 0.6) and not nz.early_ok
    assert len(fs) > max(EARLY_PX, EARLY_D) + 3


def test_a_ball_held_at_2_px_stays_at_rest_on_the_early_noise_and_leaves_by_the_gate_on_the_guess(cam):
    """The rest's gate on the host's 0.6 px guess false-leaves a 2 px camera's held ball within ~6 frames (§4.12); waiting for the
    early estimate and re-making the frames kept before it with it holds the rest (6 seeds, 80 frames of hold)."""
    left = {0: 0, 1: 0}
    for seed in range(1, 7):
        for early in (0, 1):
            f = flight(cam, learn=False)
            f.noise = Noise((0.6, 0.6), early=early)
            for fm in frames(cam, hold_then_drop(cam), 80, seed, 2.0):
                f.frame(fm, np.eye(3))
            left[early] += not f.rest
            if early:
                assert f._rcal and f._rs[0] == EARLY_SCALE  # (the first frames re-made with the early noise)
    assert left[0] >= 5 and left[1] <= 1, left


def test_a_ball_held_on_the_guessed_noise_is_not_left_by_the_early_fall_test(cam):
    """The early fall test (Δχ² 5 over the first EARLY_J onsets) is for a noise that is known: on the host's 0.6 px guess a ball
    held at 1 px left within 15 frames in 11 of 40 holds (28 %); with the test held back until the noise is learned, 1 of 40 (the
    search over every onset, as main)."""
    left = 0
    for seed in range(1, 21):
        f = flight(cam)
        for fm in frames(cam, hold_then_drop(cam), 60, seed, 1.0):
            f.frame(fm, np.eye(3))
        left += not f.rest
    assert left <= 2, left


def test_a_fall_from_the_first_sighting_is_left_earlier_than_by_the_search_over_every_onset(cam):
    """A serve dropped as it is first seen, on a learned noise (a session's later serve): the exit tests an onset in the first
    EARLY_J frames at a Δχ² of 5, not 30 (1 px)."""
    gone = {}
    for early in (0.0, 5.0):
        out = []
        for seed in range(1, 9):
            f = flight(cam)
            prime(SimpleNamespace(flight=f), 1.0, 1.0 * 5 / 3)
            f.rest_early = early
            for k, fm in enumerate(frames(cam, dropped_at_first_sight(cam), 40, seed, 1.0)):
                f.frame(fm, np.eye(3))
                if not f.rest and k > 0:
                    out.append(k)
                    break
            else:
                out.append(99)
        gone[early] = out
    assert np.median(gone[5.0]) < np.median(gone[0.0]) and sum(a <= b for a, b in zip(gone[5.0], gone[0.0])) >= 7, gone


def test_the_falls_restart_spread_is_the_specs(cam):
    f = flight(cam)
    assert f.rest_v == pytest.approx(50.0) and f.rest_early == pytest.approx(5.0)
