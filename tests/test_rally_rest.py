"""The rally filter's rest state (host/wallrest.py, docs/rally.md §4.10): a serve's ball held in a hand is not the model's
falling ball. It rests (v = 0, no gravity, not planned on) until the fall's statistic (host/fallonset.py, the tilt learner's)
finds it, or its frames leave the gate of one point; the filter then restarts on it and replays the frames."""

import json
from types import SimpleNamespace

import numpy as np
import pytest

from balance.ball import BALLS
from balance.camera import Camera
from balance.wall import Wall
from catching.machine import ASSETS
from host import fallonset, wallrest
from host.flight import FlightSpec
from host.rallier import RSPEC, Rally
from host.wallearn import Noise
from host.wallflight import WallFlight
from rally.orbit import Setup
from tests.test_rally_robust import fall_exact

BALL = BALLS["tennis"]
HZ = 120


@pytest.fixture(scope="module")
def cam():
    return Camera(json.loads((ASSETS / "rig.json").read_text()))


def frames(cam, held, n, seed, t0=0.0, px=1.0, **kw):
    """(frame, truth z, truth vz) of a ball let go 600 mm over the plate after `held` frames at rest."""
    start = cam.center + [10.0, -5.0, cam.plate_top + 600.0]
    t, q = fall_exact(held=held, n=n, eye=cam.eye, start=start, **kw)
    v = np.gradient(q, t, axis=0)
    rng, I3, out = np.random.default_rng(seed), np.eye(3), []
    for tk, qk, vk in zip(t, q, v):
        u = cam.project(qk, I3)
        d = cam.diameter(qk, I3, BALL.radius * 1e3, u)
        out.append((SimpleNamespace(t=t0 + tk, px=u + rng.normal(0, px, 2), d_px=d + rng.normal(0, px * 5 / 3)), qk, vk))
    return out


def flight(cam, rest=True, learn=True):
    f = WallFlight(cam, BALL, lambda t: (-np.inf, 0.0), FlightSpec(px=1.0, d_px=5 / 3))
    f.rest_on = rest
    if learn:
        f.noise = Noise((1.0, 5 / 3))  # (the rally's: host/rallier.py; ready ~44 frames in)
    return f


def run(f, fr, upto=None):
    for frame, _, _ in fr[:upto]:
        f.frame(frame, np.eye(3))
    return f


def vz_error(f, fr, k):
    return f.at(fr[k][0].t)["vel"][2] - fr[k][2][2]


def test_the_fall_statistic_is_one_sided_and_finds_the_corner():
    rng = np.random.default_rng(0)
    t = np.arange(60) / HZ
    var = np.full(60, 15.0 ** 2)
    z = np.where(t < 0.2, 0.0, -0.5 * 9810.0 * np.maximum(t - 0.2, 0.0) ** 2) + rng.normal(0, 15.0, 60)
    j = fallonset.fall_onset(t, z, var, 8)
    assert j is not None and abs(j - 24) <= 6
    assert fallonset.fall_onset(t, rng.normal(0, 15.0, 60), var, 8) is None  # at rest
    assert fallonset.fall_onset(t, -z + rng.normal(0, 1.0, 60), var, 8) is None  # rising: the sign is gravity's
    with pytest.raises(ValueError):
        fallonset.fall_onset(t, z, np.zeros(60), 8)


def test_the_gate_is_chi2s_tail():
    for dof, q in ((3, 16.27), (12, 32.91), (69, 111.06)):  # (scipy chi2.ppf(0.999): the 3.09σ point)
        assert abs(wallrest.gate(dof, 3.0902) / wallrest.MARGIN / q - 1) < 0.02
    assert wallrest.gate(69) > 1.25 * wallrest.gate(69, 3.0902)  # (5σ and the margin: well past the 3σ point)


@pytest.mark.parametrize("seed", [1, 2, 3])
def test_a_held_ball_rests_with_v_zero_then_the_fall_restarts_the_filter(cam, seed):
    """Noise learned (ready after ~44 frames of the hold): the fall is found within ~12-20 frames of the release."""
    fr = frames(cam, held=90, n=45, seed=seed)
    f = flight(cam)
    run(f, fr, 90)
    e = f.at(fr[89][0].t)
    assert f.rest and e["rest"] and e["ok"] and not np.any(e["vel"])
    assert np.linalg.norm(e["pos"] - fr[89][1]) < 15.0  # (the mean of ≤ 24 frames at 15 mm along the ray)
    left = None
    for k in range(90, 135):
        f.frame(fr[k][0], np.eye(3))
        if left is None and not f.rest:
            left = k
    assert left is not None and left - 90 <= 20, left  # (the fall found within ~12-20 frames of the release)
    assert f.rest_stats == {"begin": 1, "fall": 1, "moved": 0, "fault": 0}
    assert abs(vz_error(f, fr, 134)) < 250.0
    assert f.faults.total == 0 and f.n > 20


def test_a_filter_with_no_noise_learner_asks_four_times_the_evidence(cam):
    fr = frames(cam, held=90, n=45, seed=1)
    f = flight(cam, learn=False)
    run(f, fr, 90)
    left = next(k for k in range(90, 135) if (f.frame(fr[k][0], np.eye(3)), not f.rest)[1])
    assert f.rest_stats["fall"] == 1 and 12 < left - 90 <= 26, left


def test_without_the_rest_a_held_ball_is_dragged_to_a_velocity_it_never_had(cam):
    fr = frames(cam, held=90, n=45, seed=2)
    off = run(flight(cam, rest=False), fr, 90)
    assert off.at(fr[89][0].t)["vel"][2] < -500.0  # (the doc's -1300 mm/s: §4.9)
    on = run(flight(cam), fr, 90)
    assert on.at(fr[89][0].t)["vel"][2] == 0.0


def test_a_ball_let_go_at_once_leaves_the_rest_by_its_fall(cam):
    errs = []
    for seed in range(1, 6):
        fr = frames(cam, held=0, n=40, seed=seed)
        f = flight(cam)
        run(f, fr)
        assert not f.rest and f.rest_stats["fall"] + f.rest_stats["moved"] == 1, (seed, f.rest_stats)
        errs.append(abs(vz_error(f, fr, 39)))
    assert max(errs) < 250.0, errs


def test_a_ball_found_moving_leaves_the_rest_by_the_gate(cam):
    fr = frames(cam, held=0, n=40, seed=1, v0=(2000.0, 0.0, 0.0))  # (thrown sideways: 17 mm a frame, across the ray, where the frames are sharp)
    f = flight(cam)
    run(f, fr, 12)
    assert not f.rest and f.rest_stats["moved"] == 1 and f.rest_stats["fall"] == 0


def test_a_ball_lost_and_found_again_rests_again(cam):
    f = flight(cam)
    first = frames(cam, held=30, n=0, seed=1)
    run(f, first)
    r0 = f.resets
    run(f, frames(cam, held=30, n=0, seed=2, t0=first[-1][0].t + 0.5))
    assert f.resets == r0 + 1 and f.rest and f.rest_stats["begin"] == 2


def test_a_rest_with_the_flag_off_is_the_old_filter(cam):
    fr = frames(cam, held=0, n=30, seed=3)
    f = run(flight(cam, rest=False), fr)
    assert not f.rest and not hasattr(f, "rest_stats") and not f.__dict__.get("_rt")


def test_a_tilt_that_moves_while_resting_turns_the_kept_frames_with_it(cam):
    fr = frames(cam, held=40, n=0, seed=1)
    f = run(flight(cam), fr)
    before = f.at(fr[-1][0].t)["pos"].copy()
    f.set_tilt(np.radians([1.0, -0.5, 0.0]))
    after = f.at(fr[-1][0].t)["pos"]
    assert f.rest and 1.0 < np.linalg.norm(after - before) < 60.0  # (turned about the eye, ~0.6 m away: ~10 mm)
    mu = f._rest_mean()[0]
    assert np.linalg.norm(mu - after) < 1e-6  # (the kept frames turned with the state: their mean is the state)


@pytest.fixture(scope="module")
def rally(cam):
    return Rally(BALL, cam, Setup(Wall(distance=0.3, azimuth=270.0), 0.8), RSPEC, FlightSpec(px=1.0, d_px=5 / 3))


def test_the_rally_plans_nothing_on_a_resting_ball_and_plans_the_fall(cam, rally):
    fr = frames(cam, held=60, n=60, seed=2)
    rally.paths = rally._rest(0.0, 0.0)
    for k in range(60):
        rally.flight.frame(fr[k][0], np.eye(3))
        rally._plan(fr[k][0].t + 0.01)
    assert rally.flight.rest and rally.stats["plans"] + rally.stats["failed"] == 0 and rally.pending is None
    for k in range(60, 120):
        rally.flight.frame(fr[k][0], np.eye(3))
        rally._plan(fr[k][0].t + 0.01)
    assert not rally.flight.rest and rally.stats["plans"] + rally.stats["failed"] > 0
