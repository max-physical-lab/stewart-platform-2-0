"""control/ballfit.py: what a rolling ball shows of itself and of the plate, from the acceleration that the tilt does not explain."""

import json
import math

import numpy as np
import pytest

from control.ballfit import ANSWER_SD, MEMORY_S, ODD_S, ROLL_SD, BallFit
from tests.ball_box import ROLL, toward

DT = 1 / 800
LEVEL = np.array([90.0, -120.0])  # mm/s²


def _seen(fit, way, tilt, secs, roll=ROLL, answer=1.0, t0=0.0):
    """`fit` shown `secs` of a ball rolling toward way(t) degrees on the tilt (mm/s², degrees) tilt(t)."""
    for i in range(round(secs / DT)):
        t = t0 + i * DT
        against, (size, deg) = -toward(way(t)), tilt(t)
        a = size * toward(deg)
        fit.add(DT, against, a, LEVEL + roll * against + (answer - 1) * a)
    return fit.now


def _round(t):
    return 360 * t / 2.0


def _inward(t):
    return 700.0, _round(t) + 90


@pytest.mark.parametrize(("roll", "answer"), [(0.0, 1.0), (ROLL, 1.0), (300.0, 0.74), (30.0, 1.1)])
def test_a_ball_that_goes_round_shows_the_level_its_resistance_and_its_answer(roll, answer):
    now = _seen(BallFit(400.0, 0.35), _round, _inward, 4.0, roll, answer)
    assert now.roll == pytest.approx(roll, abs=0.02 * ROLL_SD)
    assert now.answer == pytest.approx(answer, abs=0.02)
    assert now.level == pytest.approx(LEVEL, abs=8.0)
    assert json.loads(json.dumps(now.told())) == {
        "level": pytest.approx(list(now.level), abs=0.05),
        "level_sd": pytest.approx(now.level_sd, abs=0.05),
        "roll": pytest.approx(now.roll, abs=0.05),
        "roll_sd": pytest.approx(now.roll_sd, abs=0.05),
        "answer": pytest.approx(now.answer, abs=5e-4),
        "answer_sd": pytest.approx(now.answer_sd, abs=5e-4),
    }


def test_nothing_is_known_of_a_new_ball():
    fit = BallFit(400.0, 0.35)
    for _ in range(2):
        now = fit.now
        assert (now.roll, now.roll_sd, now.answer, now.answer_sd, now.level_sd) == (0.0, ROLL_SD, 1.0, ANSWER_SD, math.inf)
        assert np.array_equal(now.level, np.zeros(2)) and now.told()["level_sd"] is None
        _seen(fit, _round, _inward, 4.0, 300.0, 0.74)
        fit.forget()


def test_a_ball_that_rolls_one_way_shows_a_level_and_leaves_its_resistance_unknown():
    now = _seen(BallFit(400.0, 0.35), lambda t: 30.0, lambda t: (0.0, 0.0), 4.0)
    assert now.level == pytest.approx(LEVEL - ROLL * toward(30.0), abs=1.0)
    assert (now.roll, now.answer) == (0.0, 1.0)
    assert now.roll_sd == pytest.approx(ROLL_SD, rel=1e-3) and now.answer_sd == pytest.approx(ANSWER_SD, rel=1e-3)
    assert now.level_sd > 0.9 * ROLL_SD  # (what is laid to the level may be all resistance)


def test_a_ball_that_speeds_up_and_slows_on_one_line_shows_its_answer_and_not_its_resistance():
    now = _seen(BallFit(400.0, 0.35), lambda t: 30.0, lambda t: (900.0 * math.cos(math.pi * t), 30.0), 2.0, answer=0.74)
    assert now.answer == pytest.approx(0.74, abs=0.03)
    assert now.answer_sd < 0.25 * ANSWER_SD
    assert now.roll == 0.0 and now.roll_sd == pytest.approx(ROLL_SD, rel=1e-3)


@pytest.mark.parametrize("noise", [60.0, 200.0])
def test_the_deviations_say_how_far_off_the_numbers_are(noise):
    """Each reading lasts MISSED_S: 100 fits of noisy readings scatter as their own deviations say."""
    off = []
    for seed in range(100):
        rng, fit = np.random.default_rng(seed), BallFit(1e3, 10.0)
        for i in range(20):  # 4 s
            t, more = 0.2 * i, rng.normal(0, noise, 2)
            against, (size, deg) = -toward(_round(t)), _inward(t)
            a = size * toward(deg)
            fit.add(0.2, against, a, LEVEL + 400.0 * against + more)
        now = fit.now
        off.append(((now.roll - 400.0) / now.roll_sd, (now.answer - 1) / now.answer_sd, *((now.level - LEVEL) / now.level_sd)))
    scatter = np.sqrt(np.mean(np.square(off), axis=0))
    assert (scatter > 0.5).all() and (scatter < 1.5).all(), scatter


def test_an_answer_the_ball_does_not_keep_to_stays_uncertain_and_near_the_models():
    """Readings that no level, resistance and answer explain: a hand at the ball."""
    rng = np.random.default_rng(3)
    fit, calm = BallFit(400.0, 0.35), _seen(BallFit(400.0, 0.35), _round, _inward, 2.0)
    for i in range(round(2.0 / DT)):
        if i % 160 == 0:
            push = rng.normal(0, 600, 2)
        against, (size, deg) = -toward(_round(i * DT)), _inward(i * DT)
        fit.add(DT, against, size * toward(deg), push)
    assert fit.now.roll_sd > 3 * calm.roll_sd and fit.now.answer_sd > 3 * calm.answer_sd


@pytest.mark.parametrize(("roll", "answer"), [(300.0, 1.0), (-300.0, 1.0), (ROLL, 0.2), (ROLL, 1.9)])
def test_no_more_is_learnt_than_the_bounds_and_nothing_where_they_are_0(roll, answer):
    now = _seen(BallFit(200.0, 0.3), _round, _inward, 4.0, roll, answer)
    if answer == 1.0:
        assert now.roll == min(max(roll, 0.0), 200.0)
    else:
        assert now.answer == pytest.approx(1 + math.copysign(0.3, answer - 1))
    now = _seen(BallFit(0.0, 0.0), _round, _inward, 4.0, roll, answer)
    assert (now.roll, now.answer) == (0.0, 1.0)


def test_what_was_shown_long_ago_is_forgotten():
    fit = BallFit(400.0, 0.35)
    _seen(fit, _round, _inward, 20.0, 300.0)
    now = _seen(fit, _round, _inward, 2 * MEMORY_S, ROLL, t0=20.0)
    assert ROLL < now.roll < ROLL + 0.2 * (300.0 - ROLL)


def test_what_a_hand_does_to_the_ball_for_a_moment_is_not_taken_for_its_own():
    fit = BallFit(400.0, 0.35)
    before = _seen(fit, _round, _inward, 3.0)
    assert _seen(fit, _round, _inward, 0.8 * ODD_S, 1200.0, t0=3.0) == before
    now = _seen(fit, _round, _inward, 1.0, t0=3.0 + 0.8 * ODD_S)
    assert (now.roll, now.answer) == (pytest.approx(ROLL, abs=2.0), pytest.approx(1.0, abs=0.01))


def test_another_ball_put_in_its_place_is_learnt_anew():
    fit = BallFit(400.0, 0.35)
    _seen(fit, _round, _inward, 8.0, 380.0)
    now = _seen(fit, _round, _inward, ODD_S + 1.5, 20.0, 0.8, t0=8.0)
    assert (now.roll, now.answer) == (pytest.approx(20.0, abs=10.0), pytest.approx(0.8, abs=0.02))
