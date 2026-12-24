"""The resistance of a rolling ball, learnt by the filter (control/estimator.py) and used by the law on the ball's way (control/balancer.py). The plate and
the ball are the filter's own model (tests/ball_box.py)."""

import math

import numpy as np
import pytest

from control.estimator import ROLLS, BallKF, KFSpec, resistance
from control.reference import path
from tests.ball_box import DT, FRAME, ROLL, K, run, toward

OFF = KFSpec(roll_max=0.0)
LEAN = 150.0  # mm/s²
LATE = 0.015  # s, the plate behind what the law reckons with, as REAL's is
SETTLED = round(4 / DT)  # ticks: the path has grown, and the ball gone round once


def _circle(duration=12.0, size=60.0, lap=3.0):
    return path("circle", size, lap, 1.5, duration)


class Told(BallKF):
    """A filter that was told a resistance and learns none."""

    def __init__(self, roll):
        super().__init__(K)
        self.roll = roll

    def _learn_roll(self, x, dt):
        pass


def _off(way, kf, **kw):
    """rms and most mm off the path once the ball goes round it."""
    p, _, _ = run(way.duration, path=way, kf=kf, late=LATE, **kw)
    r = np.hypot(*(p - way.at(np.arange(len(p)) * DT)[0]).T)[SETTLED : -round(way.ramp / DT)]
    return float(np.sqrt(np.mean(r**2))), float(r.max())


def _rolled(kf, v_of, missing, t0=0.0, secs=4.0, rolls=True):
    """`kf` shown a ball on a level plate at the velocity v_of(t), the plate told what makes it go so but for `missing`(v) mm/s²; the bias after."""
    p = kf.state()["pos"] if kf.x is not None else np.zeros(2)
    for i in range(round(secs / DT)):
        t = i * DT
        v, w = v_of(t), v_of(t + DT)
        if i % FRAME == 0:
            kf.correct(t0 + t, p)
        kf.predict(t0 + t + DT, (w - v) / DT - missing(v), rolls)
        p = p + (v + w) / 2 * DT
    return kf.state()["bias"]


def _turning(speed, lap=2.0):
    return lambda t: speed * toward(360 * t / lap)


def _resisted(roll, lean=(0.0, 0.0)):
    return lambda v: np.array(lean) - roll * v / math.hypot(*v)


@pytest.mark.parametrize("roll", [0.0, ROLL, 300.0])
@pytest.mark.parametrize("lean", [(0.0, 0.0), (LEAN, 0.0), (0.0, -LEAN)])
def test_the_resistance_and_the_lean_of_a_ball_that_goes_round_are_told_apart(roll, lean):
    kf, v_of = BallKF(K), _turning(150.0)
    bias = _rolled(kf, v_of, _resisted(roll, lean))
    assert 0.85 * roll - 1.0 < kf.roll < roll + 5.0  # (4 s of it against ROLL_FREE_S, and its first moments)
    now = v_of(4.0)
    assert bias == pytest.approx(
        lean - roll * now / math.hypot(*now), abs=25.0
    )  # (the whole of it, as if nothing were learnt)


def test_the_resistance_of_a_ball_that_goes_to_and_fro_is_learnt():
    kf = BallKF(K)
    _rolled(
        kf,
        lambda t: 300.0 * math.sin(2 * math.pi * t / 2.0) * toward(30),
        _resisted_or_still(ROLL, LEAN * toward(80)),
        secs=6.0,
    )
    assert kf.roll == pytest.approx(ROLL, abs=25.0)


def _resisted_or_still(roll, lean):
    return lambda v: lean - roll * v / max(math.hypot(*v), 1.0)


@pytest.mark.parametrize("against", [-250.0, 0.0, 250.0])
def test_a_ball_that_rolls_one_way_only_teaches_no_resistance(against):
    """A lean and a resistance do the same to it."""
    kf = BallKF(K)
    bias = _rolled(kf, lambda t: 150.0 * toward(20), lambda v: against * toward(20), secs=2.0)
    assert kf.roll < 1.0
    assert bias == pytest.approx(against * toward(20), abs=5.0)


def test_a_ball_too_slow_to_roll_for_certain_teaches_nothing():
    kf = BallKF(K)
    _rolled(kf, _turning(0.9 * ROLLS), _resisted(ROLL))
    assert kf.roll == 0.0


def test_no_more_than_the_bound_is_learnt_and_none_where_it_is_0():
    kf = BallKF(K, KFSpec(roll_max=80.0))
    _rolled(kf, _turning(150.0), _resisted(ROLL))
    assert kf.roll == 80.0
    kf = BallKF(K, OFF)
    _rolled(kf, _turning(150.0), _resisted(ROLL))
    assert kf.roll == 0.0


def test_a_ball_that_is_driven_on_reads_as_one_without_resistance():
    kf = BallKF(K)
    _rolled(kf, _turning(150.0), _resisted(-100.0))
    assert kf.roll == 0.0


def test_what_was_learnt_long_ago_is_forgotten():
    kf = BallKF(K)
    _rolled(kf, _turning(150.0), _resisted(300.0), secs=20.0)
    _rolled(kf, _turning(150.0), _resisted(ROLL), t0=20.0, secs=16.0)
    assert ROLL < kf.roll < ROLL + 0.2 * (300.0 - ROLL)


def test_another_ball_starts_without_resistance_and_teaches_its_own():
    kf = BallKF(K)
    _rolled(kf, _turning(150.0), _resisted(300.0))
    kf.restart()
    assert kf.roll == 0.0
    _rolled(kf, _turning(150.0), _resisted(ROLL), t0=4.0)
    assert kf.roll == pytest.approx(ROLL, rel=0.15)


@pytest.mark.parametrize("roll", [0.0, 300.0])
def test_the_bound_of_the_bias_holds_for_the_resistance_learnt_and_the_rest_together(roll):
    spec, kf, v_of = KFSpec(), BallKF(K), _turning(150.0)
    _rolled(kf, v_of, _resisted(roll))
    most, t = 0.0, 4.0
    p, v = kf.state()["pos"], v_of(4.0)
    for _ in range(round(0.4 / DT)):  # 900 mm/s² on top, along the motion or against it: a push
        kf.predict(t := t + DT, np.zeros(2), True)
        v = v - 900.0 * toward(0) * DT
        p = p + v * DT
        kf.correct(t, p)
        most = max(most, np.hypot(*(kf.x[:, 2] + resistance(kf.x[:, 1], kf.told))))
        assert np.hypot(*kf.state()["bias"]) <= 1.05 * spec.bias_max  # (a tick's speed may have turned since the frame)
    assert most > 0.95 * spec.bias_max


@pytest.mark.parametrize(
    ("speed", "share"), [(0.0, 0.0), (15.0, 0.0), (30.0, 0.0), (45.0, 0.5), (60.0, 1.0), (400.0, 1.0)]
)
def test_the_resistance_pulls_against_the_motion_and_not_at_all_on_a_ball_that_may_be_held(speed, share):
    for deg in (0, 70, 200):
        assert resistance(speed * toward(deg), ROLL) == pytest.approx(-share * ROLL * toward(deg), abs=1e-9)


@pytest.mark.parametrize("lean", [0.0, LEAN])
def test_a_ball_goes_round_its_path_far_closer_once_its_resistance_is_learnt(lean):
    load = {"load": lambda t: lean * toward(100)}
    today, learnt = _off(_circle(), BallKF(K, OFF), **load), _off(_circle(), kf := BallKF(K), **load)
    assert kf.roll == pytest.approx(ROLL, rel=0.2)
    assert today[0] > 3.0
    assert learnt[0] < 0.4 * today[0]


@pytest.mark.parametrize("wrong", [0.5, 1.5, 2.0])
@pytest.mark.parametrize(
    "way",
    [_circle(), _circle(size=90.0, lap=2.2), path("figure8", 80.0, 4.0, 1.5, 12.0)],
    ids=["slow", "fast", "eight"],
)
def test_a_resistance_that_is_wrong_by_half_or_by_two_keeps_the_ball_no_farther_off_its_path_than_none(way, wrong):
    none, told = _off(way, BallKF(K, OFF)), _off(way, Told(wrong * ROLL))
    assert told[0] <= 1.05 * none[0]
    assert told[1] <= 1.1 * none[1]


def test_off_a_path_the_resistance_is_learnt_and_the_filter_goes_on_as_without_it():
    kf, none = BallKF(K), BallKF(K, OFF)
    for f in (kf, none):
        _rolled(f, _turning(150.0), _resisted(ROLL), rolls=False)
    assert kf.roll == pytest.approx(ROLL, rel=0.25)  # (the bias it learns from turns with the ball, and is late)
    assert np.array_equal(kf.x, none.x) and np.array_equal(kf.P, none.P)
    assert all(np.array_equal(kf.state()[c], none.state()[c]) for c in ("pos", "vel", "bias", "told"))


def test_the_bias_goes_on_when_a_path_begins_or_is_left_on_the_way():
    """The ball rolls on; from one tick to the next the bias told of changes by no more than the resistance, and is right again within a quarter second."""
    kf, v_of, missing = BallKF(K), _turning(150.0), _resisted(ROLL)
    _rolled(kf, v_of, missing, secs=6.0)
    for t0, rolls in ((6.0, False), (6.25, True), (6.5, False)):
        b = _rolled(kf, lambda t, t0=t0: v_of(t0 + t), missing, t0=t0, secs=0.25, rolls=rolls)
        assert b == pytest.approx(missing(v_of(t0 + 0.25)), abs=60.0)
