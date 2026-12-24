"""A ball that is pushed or held, seen by the filter (control/estimator.py) and driven by the law (control/balancer.py): the bias holds what a
leaning base and a ball's resistance can cause and no more, so the plate does not go on leaning against a push that is over.

The plate and ball are the filter's own model (tests/ball_box.py), so nothing but the filter and the law is judged."""

import math

import numpy as np
import pytest

from control.estimator import BallKF, KFSpec
from core.angle import DEG
from core.units import G_MM
from hw.ballsample import sample_ball
from tests.ball_box import DT, FRAME, LATE, ROLL, K, run, toward

RAIL = 120.0  # mm
LEAN = G_MM / (1 + K) * math.sin(1.8 * DEG)  # mm/s², the most the REAL base was seen to lean


def _push(mm_s, deg, at):
    """A push of 0.1 s from `at` s on that gives a free ball `mm_s`."""
    return lambda t: toward(deg) * mm_s / 0.1 * (at <= t < at + 0.1)


@pytest.mark.parametrize("late", [0.0, LATE])
@pytest.mark.parametrize("mm", [60.0, 100.0])
def test_a_ball_held_for_a_second_and_let_go_comes_back(mm, late):
    path, _, _ = run(3.0, held=lambda t: t < 1.0, start=mm * toward(30), late=late)
    r = np.hypot(*path.T)
    assert r.max() < mm + 1.0  # (never farther out than the hand held it)
    assert r[-400:].max() < 20.0


@pytest.mark.parametrize(
    "out, mm_s, deg, at",
    [(60.0, 200.0, 180, 0.8), (60.0, 200.0, 0, 1.9), (80.0, 150.0, 0, 1.9)],
    ids=["back while it goes out", "out while it comes back", "out while it comes back from farther"],
)
def test_a_ball_pushed_during_a_move_stays_off_the_rail(out, mm_s, deg, at):
    path, _, _ = run(3.6, _push(mm_s, deg, at), targets=((0.5, (out, 0.0)), (1.7, (0.0, 0.0))))
    r = np.hypot(*path.T)
    assert r.max() < RAIL
    assert r[-80:].max() < 20.0


@pytest.mark.parametrize("deg", [0, 45, 200])
def test_a_push_fills_the_bias_to_its_bound_whichever_way_it_goes_and_the_rest_reads_as_speed(deg):
    spec = KFSpec()
    kf, p, v = BallKF(K, spec), np.zeros(2), np.zeros(2)
    most = 0.0
    for i in range(720):
        t = i * DT
        kf.predict(t, np.zeros(2))
        if i % FRAME == 0:
            kf.correct(t, p)
        v = v + _push(300.0, deg, 0.5)(t) * DT
        p = p + v * DT
        b = kf.state()["bias"]
        if np.hypot(*b) > most:
            most, at_most = np.hypot(*b), b
    assert most == pytest.approx(spec.bias_max, rel=1e-9)
    assert at_most == pytest.approx(spec.bias_max * toward(deg), abs=5.0)  # shortened, not turned
    s = kf.state()  # 0.3 s after the push
    assert s["vel"] == pytest.approx(v, abs=15.0)
    assert np.hypot(*s["bias"]) < 60.0


def test_a_trials_own_bound_holds_in_place_of_the_default_and_after_the_filter_starts_anew():
    """A push over the bound, then `restart` (another ball: host/session/modes.py) and the same push again."""
    for bias_max in (300.0, 900.0):
        kf, p, v = BallKF(K, KFSpec(bias_max=bias_max)), np.zeros(2), np.zeros(2)
        most = [0.0, 0.0]
        for i in range(1440):
            t, again = i * DT, i >= 720
            kf.predict(t, np.zeros(2))
            if i == 720:
                kf.restart()
                v = np.zeros(2)
            if i % FRAME == 0:
                kf.correct(t, p)
            v = v + (_push(300.0, 45, 0.5)(t) + _push(300.0, 45, 1.4)(t)) * DT
            p = p + v * DT
            most[again] = max(most[again], np.hypot(*kf.state()["bias"]))
        assert most == pytest.approx([bias_max, bias_max], rel=1e-9)


def test_the_bias_still_learns_the_lean_of_the_base():
    """A lean as large as REAL's: what the bias reads is off it by the ball's resistance and little more, and the ball stays by its target."""
    for deg in (0, 135, 250):
        path, bias, _ = run(2.0, lambda t, d=deg: LEAN * toward(d))
        assert np.hypot(*(bias[400:] - LEAN * toward(deg)).T).max() < 1.5 * ROLL
        assert np.hypot(*path.T).max() < 10.0


def test_the_bound_leaves_room_for_the_lean_and_the_resistance_of_any_ball_that_rolls():
    """Not for the breakaway (`roll_s`) of one that sticks: that ball may rest off its target (control/estimator.py)."""
    balls = [sample_ball(s) for s in range(400)]
    resistance = max(G_MM * b.roll / b.radius / (1 + b.k) for b in balls)  # mm/s²
    assert KFSpec().bias_max >= LEAN + resistance
