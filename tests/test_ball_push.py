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
    duration,
    load=lambda t: np.zeros(2),
    held=lambda t: False,
    start=(0.0, 0.0),
    targets=(),
    late=LATE,
    roll=ROLL,
    noise=lambda t: 0.1,
    lag=0.0,
):
    """The ball's path (n, 2), the pull the filter has at its place (n, 2) and the tilt (n, 2) a tick, the ball at rest at `start`, told each
    target (s, (x, y)) in turn: the centre until the first. While it is `held` it stands, or goes as fast (mm/s) as `held` says. The law is told `lag` of
    the `late` s the plate is."""
    kf, law = BallKF(K), Balancer(K, (0.0, 0.0, 60.0), 19.5, lag=lag)
    law.shape(OMEGA, RATE)
    p, v, rng = np.array(start, float), np.zeros(2), np.random.default_rng(0)
    plate = deque([np.zeros(2)] * (1 + round(late / DT)), maxlen=1 + round(late / DT))
    frames, told, rows = deque(), deque(targets), []
    for i in range(round(duration / DT)):
        t = i * DT
        kf.predict(t, plate[0])  # (the host knows the plate's pose, late as it is)
        if i % FRAME == 0:
            frames.append((t, p + rng.normal(0, noise(t), 2)))
        while frames and frames[0][0] + SEEN <= t + 1e-9:
            kf.correct(*frames.popleft())
        if told and t >= told[0][0]:
            law.set_target(told.popleft()[1])
        law(t, kf.state())
        plate.append(law.a.copy())
        hand = held(t)
        if hand is False:
            v = _slowed(v + (plate[0] + load(t)) * DT, roll * DT)
        else:
            v = np.zeros(2) if hand is True else np.array(hand, float)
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


@pytest.mark.parametrize("roll", [ROLL, 4.0], ids=["tennis", "golf"])
@pytest.mark.parametrize("held_s", [0.1, 0.3, 0.6, 3.0])
@pytest.mark.parametrize("lean", [-60.0, 0.0, 60.0], ids=["leans back", "level", "leans out"])
def test_a_ball_carried_off_by_a_hand_and_let_go_does_not_go_far_past_its_target(lean, held_s, roll):
    """A hand takes the ball from its target 60 mm out against the tilt, holds it there and lets go: the plate leans only as far as it can take back, and what
    the ball did in the hand has taught it neither a lean nor a drag to push against. The base may lean the hand's way, or the plate's."""

    def held(t):
        return (120.0, 0.0) if 1.0 <= t < 1.5 else 1.5 <= t < 1.5 + held_s

    path, _, _ = _run(5.5 + held_s, lambda t: np.array([lean, 0.0]), held=held, roll=roll)
    r = np.hypot(*path.T)
    assert r.max() < 70.0 and path[:, 0].min() > -60.0 and r[-400:].max() < 20.0


@pytest.mark.parametrize("roll", [ROLL, 4.0], ids=["tennis", "golf"])
def test_a_ball_held_on_its_way_and_called_back_does_not_go_on_that_way(roll):
    path, _, _ = _run(4.0, held=lambda t: 0.5 <= t < 1.6, targets=((0.5, (60.0, 0.0)), (1.5, (-60.0, 0.0))), roll=roll)
    r = np.hypot(*path.T)
    assert path[:, 0].max() < 25.0 and r.max() < 65.0 and r[-1] == pytest.approx(60.0, abs=5.0)


@pytest.mark.parametrize("roll", [ROLL, 4.0], ids=["tennis", "golf"])
@pytest.mark.parametrize("x, to, most", [(0.0, 20.0, 60.0), (0.0, 60.0, 100.0), (25.0, 85.0, RAIL)])
def test_a_ball_held_on_its_way_and_let_go_does_not_go_far_past_its_target(x, to, most, roll):
    """The plate leans against the hand no farther than it can take back in time."""
    path, _, _ = _run(4.5, held=lambda t: t < 2.0, start=(x, 0.0), targets=((0.5, (to, 0.0)),), roll=roll, lag=LATE)
    assert path[:, 0].max() < most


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


def test_a_ball_that_nothing_holds_is_kept_at_its_place_on_a_base_that_leans():
    """A golf ball: left alone, as a tennis ball that has come to rest is, it would roll off."""
    path, _, _ = _run(6.0, lambda t: LEAN * _dir(30), start=(40.0, 0.0), roll=4.0)
    assert np.hypot(*path[-2400:].T).max() < 3.0


@pytest.mark.parametrize("roll", [ROLL, 4.0], ids=["tennis", "golf"])
def test_a_camera_that_gets_six_times_worse_during_a_move_does_not_send_the_ball_far_past(roll):
    path, _, _ = _run(
        4.0,
        targets=((0.5, (60.0, 0.0)), (1.5, (0.0, 0.0)), (2.5, (-60.0, 0.0))),
        roll=roll,
        noise=lambda t: 0.6 if t > 1.0 else 0.1,
    )
    assert np.hypot(*path.T).max() < 80.0


@pytest.mark.parametrize("roll", [ROLL, 4.0], ids=["tennis", "golf"])
def test_a_target_that_goes_on_slowly_is_followed(roll):
    """Told ten times a second by a page, round as the easiest path goes (control/balltests.py F1: 40 mm, 6 s). Each time it plans to rest there, and is
    as far behind as that takes."""
    told = tuple((1.0 + i / 10, tuple(40.0 * _dir(6.0 * i))) for i in range(60))
    path, _, _ = _run(7.0, targets=told, start=(40.0, 0.0), roll=roll)
    for t, at in told[10:]:
        assert math.dist(path[round((t + 0.1) / DT) - 1], at) < 18.0, t


@pytest.mark.parametrize("roll, off", [(ROLL, 9.5), (4.0, 1.0)], ids=["tennis", "golf"])
def test_a_target_moved_by_five_millimetres_is_gone_to(roll, off):
    """A ball that friction holds may lie as far off as after any move; at rest or while it is being led."""
    moves = ((0.5, 5.0), (2.5, 10.0), (4.5, 15.0), (6.5, 60.0), (6.6, 65.0), (6.8, 70.0), (9.0, 75.0))
    path, _, _ = _run(11.0, targets=tuple((t, x * _dir(200)) for t, x in moves), roll=roll)
    for t, x in ((2.5, 5.0), (4.5, 10.0), (6.5, 15.0), (9.0, 70.0), (11.0, 75.0)):
        assert math.dist(path[round(t / DT) - 1], x * _dir(200)) < off, t


def test_the_filter_learns_the_lean_of_the_base():
    """A lean as large as REAL's: what pulls the ball where it comes to rest is off it by no more than the ball's own resistance, within which a ball at
    rest cannot tell."""
    for deg in (0, 135, 250):
        path, pull, _ = _run(2.0, lambda t, d=deg: LEAN * _dir(d))
        assert np.hypot(*(pull[800:] - LEAN * _dir(deg)).T).max() < ROLL
        assert np.hypot(*path.T).max() < 10.0
