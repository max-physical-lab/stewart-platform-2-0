"""A ball that is pushed or held by hand, seen by the filter (control/estimator.py) and driven by the law (control/balancer.py): the plate does not go
on leaning against a push or a hand that is gone.

The plate and ball are the filter's own model (the ball accelerates by the law's tilt, late by LATE as REAL's plate is, and by what is not told:
a push, a lean, a hand), so nothing but the filter and the law is judged."""

import math
from collections import deque

import numpy as np
import pytest

from control.balancer import Balancer
from control.estimator import BallKF
from core.angle import DEG
from core.units import G_MM

K = 0.55  # I/(m r²) of the bench's tennis ball
DT, FRAME, SEEN = 1 / 800, 6, 0.02  # s a host tick, ticks a frame, s until a frame arrives
LATE = 0.04  # s
OMEGA, RATE = 18.6, 6900.0  # rad/s, mm/s³: the shaper as REAL's crank bounds it near level (Balancer.bound)
ROLL = 113.0  # mm/s², the ball's rolling resistance (REAL, median of 7 tapes)
RAIL = 120.0  # mm
LEAN = G_MM / (1 + K) * math.sin(1.8 * DEG)  # mm/s², the most the REAL base was seen to lean


def _slowed(v, dv):
    n = math.hypot(*v)
    return v * (1 - dv / n) if n > dv else v * 0.0


def _run(
    duration, load=lambda t: np.zeros(2), held=lambda t: False, start=(0.0, 0.0), targets=(), late=LATE
):
    """The ball's path (n, 2), the pull the filter has at its place (n, 2) and the tilt (n, 2) a tick, the ball at rest at `start`, told each
    target (s, (x, y)) in turn: the centre until the first."""
    kf, law = BallKF(K), Balancer(K, (0.0, 0.0, 60.0), 19.5)
    law.shape(OMEGA, RATE)
    p, v, rng = np.array(start, float), np.zeros(2), np.random.default_rng(0)
    plate = deque([np.zeros(2)] * (1 + round(late / DT)), maxlen=1 + round(late / DT))
    frames, told, rows = deque(), deque(targets), []
    for i in range(round(duration / DT)):
        t = i * DT
        kf.predict(t, plate[0])  # (the host knows the plate's pose, late as it is)
        if i % FRAME == 0:
            frames.append((t, p + rng.normal(0, 0.1, 2)))
        while frames and frames[0][0] + SEEN <= t + 1e-9:
            kf.correct(*frames.popleft())
        if told and t >= told[0][0]:
            law.set_target(told.popleft()[1])
        law(t, kf.state())
        plate.append(law.a.copy())
        v = np.zeros(2) if held(t) else _slowed(v + (plate[0] + load(t)) * DT, ROLL * DT)
        p = p + v * DT
        rows.append((p, kf.state().get("pull", np.zeros(2)), law.a))
    return (np.array(c) for c in zip(*rows, strict=True))


def _dir(deg):
    return np.array([math.cos(deg * DEG), math.sin(deg * DEG)])


def _push(mm_s, deg, at):
    """A push of 0.1 s from `at` s on that gives a free ball `mm_s`."""
    return lambda t: _dir(deg) * mm_s / 0.1 * (at <= t < at + 0.1)


@pytest.mark.parametrize("late", [0.0, LATE])
@pytest.mark.parametrize("mm", [60.0, 100.0])
def test_a_ball_held_for_a_second_and_let_go_comes_back(mm, late):
    path, _, _ = _run(3.0, held=lambda t: t < 1.0, start=mm * _dir(30), late=late)
    r = np.hypot(*path.T)
    assert r.max() < mm + 1.0  # (never farther out than the hand held it)
    assert r[-400:].max() < 20.0


@pytest.mark.parametrize(
    "out, mm_s, deg, at",
    [(60.0, 200.0, 180, 0.8), (60.0, 200.0, 0, 1.9), (80.0, 150.0, 0, 1.9)],
    ids=["back while it goes out", "out while it comes back", "out while it comes back from farther"],
)
def test_a_ball_pushed_during_a_move_stays_off_the_rail(out, mm_s, deg, at):
    path, _, _ = _run(3.6, _push(mm_s, deg, at), targets=((0.5, (out, 0.0)), (1.7, (0.0, 0.0))))
    r = np.hypot(*path.T)
    assert r.max() < RAIL
    assert r[-80:].max() < 20.0


@pytest.mark.parametrize("deg", [0, 45, 200])
def test_a_push_reads_as_speed_and_leaves_no_bias_behind(deg):
    kf, p, v = BallKF(K), np.zeros(2), np.array([20.0, 0.0])
    for i in range(720):
        t = i * DT
        kf.predict(t, np.zeros(2))
        if i % FRAME == 0:
            kf.correct(t, p)
        v = v + _push(300.0, deg, 0.5)(t) * DT
        p = p + v * DT
    s = kf.state()  # 0.3 s after the push
    assert s["vel"] == pytest.approx(v, abs=15.0)
    assert np.hypot(*s["bias"]) < 1.5 * ROLL


def test_the_filter_learns_the_lean_of_the_base():
    """A lean as large as REAL's: what pulls the ball where it comes to rest is off it by no more than the ball's own resistance, within which a ball at
    rest cannot tell."""
    for deg in (0, 135, 250):
        path, pull, _ = _run(2.0, lambda t, d=deg: LEAN * _dir(d))
        assert np.hypot(*(pull[800:] - LEAN * _dir(deg)).T).max() < ROLL
        assert np.hypot(*path.T).max() < 10.0
