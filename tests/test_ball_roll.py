"""What the filter learns of a rolling ball (control/estimator.py, control/ballfit.py), and what the law makes of it on a path (control/balancer.py). The
plate and the ball are the filter's own model (tests/ball_box.py)."""

import math
from functools import cache

import numpy as np
import pytest

from control.ballfit import UNKNOWN
from control.estimator import NOISE_GAP, ROLLS, BallKF, KFSpec, resistance
from control.reference import path
from tests.ball_box import DT, FRAME, ROLL, SEEN, K, run, toward

OFF = KFSpec(roll_max=0.0, answer_max=0.0)
LEAN = 150.0  # mm/s²
LATE = 0.015  # s, the plate behind what the law reckons with, as REAL's is
SETTLED = round(4 / DT)  # ticks: the path has grown, and the ball gone round once


def _circle(duration=8.0, size=60.0, lap=3.0):
    return path("circle", size, lap, 1.5, duration)


class Told(BallKF):
    """A filter that was told a resistance and an answer to the tilt, and learns none."""

    def __init__(self, roll, answer):
        super().__init__(K)
        self.fit.now = UNKNOWN._replace(roll=roll, answer=answer)

    def _learn(self, dt):
        pass


def _off(way, kf, begins=0.0, **kw):
    """rms and most mm off the path once the ball goes round it."""
    p, _, _ = run(begins + way.duration, path=way, begins=begins, kf=kf, **{"late": LATE, **kw})
    p = p[round(begins / DT) :]
    r = np.hypot(*(p - way.at(np.arange(len(p)) * DT)[0]).T)[SETTLED : -round(way.ramp / DT)]
    return float(np.sqrt(np.mean(r**2))), float(r.max())


def _rolled(kf, v_of, missing, t0=0.0, secs=4.0, led=True, answer=1.0, start=(0.0, 0.0), late=0.0, frames=lambda t: True, each=lambda t: None):
    """`kf` shown a ball at the velocity v_of(t) on a plate told what makes it go so but for `missing`(v) mm/s² and its `answer`; `each`(t) after every tick;
    frames `late` s after they were taken, where `frames`(t)."""
    p, sent = kf.state()["pos"] if kf.x is not None else np.array(start), []
    for i in range(round(secs / DT)):
        t = i * DT
        v, w = v_of(t), v_of(t + DT)
        if i % FRAME == 0 and frames(t):
            sent.append((t0 + t, p))
        while sent and sent[0][0] + late <= t0 + t + 1e-9:
            kf.correct(*sent.pop(0))
        kf.predict(t0 + t + DT, ((w - v) / DT - missing(v)) / answer, led)
        p = p + (v + w) / 2 * DT
        each(t + DT)


def _turning(speed, lap=2.0):
    return lambda t: speed * toward(360 * t / lap)


def _resisted(roll, lean=(0.0, 0.0)):
    return lambda v: np.array(lean) - roll * v / max(math.hypot(*v), 1e-9)


@pytest.mark.parametrize("led", [False, True])
@pytest.mark.parametrize(
    ("roll", "answer", "lean"),
    [(0.0, 1.0, (0.0, 0.0)), (ROLL, 1.0, (LEAN, 0.0)), (300.0, 0.74, (0.0, -LEAN)), (30.0, 1.1, (0.0, 0.0))],
)
def test_the_resistance_the_answer_and_the_level_are_told_apart_on_a_path_and_off_it(roll, answer, lean, led):
    kf, v_of = BallKF(K), _turning(150.0)
    _rolled(kf, v_of, _resisted(roll, lean), led=led, answer=answer)
    now = kf.state()["fit"]
    assert now.roll == pytest.approx(roll, abs=max(12.0, 2 * now.roll_sd)) and now.roll_sd < 25.0
    assert now.answer == pytest.approx(answer, abs=0.03) and now.answer_sd < 0.06
    assert now.level == pytest.approx(np.array(lean), abs=25.0) and now.level_sd < 25.0


def test_the_bias_is_the_whole_of_what_the_tilt_does_not_explain_and_on_a_path_is_told_the_law_without_the_balls_own():
    kf, v_of, lean = BallKF(K), _turning(150.0), np.array([LEAN, 0.0])
    _rolled(kf, v_of, _resisted(ROLL, lean), secs=6.0, answer=0.74)
    s, v = kf.state(), v_of(6.0)
    a = ((v_of(6.0) - v_of(6.0 - DT)) / DT - _resisted(ROLL, lean)(v)) / 0.74
    assert s["bias"] == pytest.approx(_resisted(ROLL, lean)(v) + (0.74 - 1) * a, abs=20.0)
    rest, roll, answer = s["led"]
    assert (roll, answer) == (s["fit"].roll, s["fit"].answer)
    assert rest == pytest.approx(lean, abs=20.0)


def _still_or_slow(kf):
    _rolled(kf, _turning(0.9 * ROLLS), _resisted(ROLL))


def _at_the_rail(kf):
    """Round the rail, which takes the tilt's push outward from it."""
    v_of = _turning(2 * math.pi * 116.0 / 2.0)
    _rolled(kf, v_of, lambda v: 300.0 * toward(math.degrees(math.atan2(v[1], v[0])) + 90), start=(0.0, -116.0))


@pytest.mark.parametrize("ball", [_still_or_slow, _at_the_rail])
def test_a_ball_that_does_not_roll_freely_teaches_nothing(ball):
    kf = BallKF(K)
    ball(kf)
    assert kf.fit.now is UNKNOWN


def test_a_ball_that_no_frame_shows_teaches_nothing():
    kf, v_of, missing = BallKF(K), _turning(150.0), _resisted(ROLL)
    _rolled(kf, v_of, missing, secs=2.0)
    _rolled(kf, v_of, missing, t0=2.0, secs=NOISE_GAP + 0.02, frames=lambda t: False)
    now = kf.fit.now
    _rolled(kf, v_of, missing, t0=2.0 + NOISE_GAP + 0.02, secs=0.5, frames=lambda t: False)
    assert now is not UNKNOWN and kf.fit.now is now


def test_a_load_past_what_the_bias_holds_is_taken_for_no_resistance_and_no_answer():
    kf = BallKF(K)
    _rolled(kf, _turning(150.0), lambda v: 900.0 * toward(40))
    assert kf.fit.now.roll < 0.2 * ROLL and kf.fit.now.answer == pytest.approx(1.0, abs=0.05)


def test_another_ball_starts_as_with_a_new_filter():
    kf, new, v_of = BallKF(K), BallKF(K), _turning(150.0)
    _rolled(kf, v_of, _resisted(300.0), answer=0.74)
    kf.restart()
    new.t = kf.t
    new.hist.extend((t, None, None, a, np.zeros(2)) for t, _, _, a, _ in kf.hist)
    new.r = kf.r  # (the camera's noise is no matter of the ball)
    assert kf.state() == {"ok": False} and kf.fit.now is UNKNOWN
    for f in (kf, new):
        _rolled(f, v_of, _resisted(ROLL), t0=4.0, secs=1.0)
    assert np.array_equal(kf.x, new.x) and np.array_equal(kf.P, new.P)


def test_off_a_path_the_filter_goes_on_as_one_that_learns_nothing():
    kf, none = BallKF(K), BallKF(K, OFF)
    for f in (kf, none):
        _rolled(f, _turning(150.0), _resisted(ROLL), led=False, late=SEEN)
    assert np.array_equal(kf.x, none.x) and np.array_equal(kf.P, none.P)
    assert kf.state()["led"] is None


def test_the_bias_goes_on_when_a_path_begins_or_is_left_on_the_way():
    """The ball rolls on: no tick turns the bias by more than the motion does, and it stays right."""
    kf, v_of, missing = BallKF(K), _turning(150.0), _resisted(300.0)
    _rolled(kf, v_of, missing, secs=6.0)
    last, most, off = [kf.state()["bias"]], [], []

    def each(t, t0):
        b = kf.state()["bias"]
        most.append(np.hypot(*(b - last.pop())))
        last.append(b)
        off.append(np.hypot(*(b - missing(v_of(t0 + t)))))

    for n, led in enumerate((False, True, False, True)):
        t0 = 6.0 + 0.5 * n
        _rolled(kf, lambda t, t0=t0: v_of(t0 + t), missing, t0=t0, secs=0.5, led=led, each=lambda t, t0=t0: each(t, t0))
    assert max(most) < 20.0  # (300 mm/s² turned by a tick, and a frame's own share)
    assert max(off) < 0.4 * 300.0  # (late off a path; on it, right again)


@pytest.mark.parametrize("answer", [1.0, 0.74])
def test_frames_that_come_late_leave_the_bias_where_frames_at_once_do(answer):
    """A late frame plays the turns of the bias since it was taken again, once each."""
    now, late = BallKF(K), BallKF(K)
    for f, by in ((now, 0.0), (late, 0.04)):
        _rolled(f, _turning(200.0, lap=1.0), _resisted(300.0), answer=answer, late=by)
    assert late.state()["bias"] == pytest.approx(now.state()["bias"], abs=25.0)
    assert late.state()["vel"] == pytest.approx(now.state()["vel"], abs=2.0)


@pytest.mark.parametrize(("roll", "answer"), [(0.0, 1.0), (300.0, 1.0), (300.0, 0.74)])
def test_a_ball_held_on_its_path_is_leant_against_no_more_than_without_what_was_learnt(roll, answer):
    spec, kf, v_of = KFSpec(), BallKF(K), _turning(150.0)
    _rolled(kf, v_of, _resisted(roll), answer=answer)
    p, t, a, most = kf.state()["pos"], 4.0, 1500.0 * toward(10), 0.0
    for i in range(round(0.6 / DT)):  # (the hand holds it, the plate leans under it)
        kf.predict(t := t + DT, a, True)
        if i % FRAME == 0:
            kf.correct(t, p)
        rest, r, _ = kf.state()["led"]
        most = max(most, np.hypot(*rest) + r)
    assert 0.9 * spec.bias_max < most <= spec.bias_max + 1e-6


@pytest.mark.parametrize(
    ("speed", "share"), [(0.0, 0.0), (15.0, 0.0), (30.0, 0.0), (45.0, 0.5), (60.0, 1.0), (400.0, 1.0)]
)
def test_the_resistance_pulls_against_the_motion_and_not_at_all_on_a_ball_that_may_be_held(speed, share):
    for deg in (0, 70, 200):
        assert resistance(speed * toward(deg), ROLL) == pytest.approx(-share * ROLL * toward(deg), abs=1e-9)


@pytest.mark.parametrize(("answer", "lean"), [(1.0, 0.0), (1.0, LEAN), (0.74, LEAN), (1.1, 0.0)])
def test_a_ball_goes_round_its_path_far_closer_once_it_has_shown_itself(answer, lean):
    ball = {"load": lambda t: lean * toward(100), "answer": answer}
    today, learnt = _off(_circle(), BallKF(K, OFF), **ball), _off(_circle(), kf := BallKF(K), **ball)
    assert kf.fit.now.roll == pytest.approx(ROLL, rel=0.1) and kf.fit.now.answer == pytest.approx(answer, abs=0.03)
    assert learnt[0] < 1.2
    assert learnt[0] < 0.4 * today[0]


@pytest.mark.parametrize("noise", [1.0, 2.0])
def test_noisy_frames_make_the_filter_slower_and_teach_it_no_wrong_numbers(noise):
    way = _circle(lap=1.8)
    _off(way, kf := BallKF(K), noise=noise, answer=0.74)
    assert kf.fit.now.roll == pytest.approx(ROLL, abs=2 * kf.fit.now.roll_sd) and kf.fit.now.answer == pytest.approx(0.74, abs=0.02)


WAYS = {"slow": _circle(), "fast": _circle(size=90.0, lap=2.2), "eight": path("figure8", 80.0, 4.0, 1.5, 9.0)}


@cache
def _none(way):
    return _off(WAYS[way], BallKF(K, OFF))


@pytest.mark.parametrize(("roll", "answer"), [(0.5, 1.0), (1.5, 1.0), (2.0, 1.0), (1.0, 0.9), (1.0, 1.05)])
@pytest.mark.parametrize("way", list(WAYS))
def test_numbers_that_are_wrong_keep_the_ball_no_farther_off_its_path_than_none(way, roll, answer):
    none, told = _none(way), _off(WAYS[way], Told(roll * ROLL, answer))
    assert told[0] <= none[0]
    assert told[1] <= 1.1 * none[1]


@pytest.mark.parametrize("answer", [0.65, 1.35])
@pytest.mark.parametrize("late", [LATE, 0.04])
def test_an_answer_as_wrong_as_can_be_learnt_leaves_the_ball_going_round_beside_its_path(answer, late):
    """The plate's own tilt goes through the bias, and must not come back larger."""
    assert _off(WAYS["fast"], Told(ROLL, answer), late=late)[1] < 30.0


@pytest.mark.parametrize(("roll", "answer"), [(ROLL, 1.0), (300.0, 1.0), (ROLL, 0.74)])
def test_a_ball_held_on_its_path_and_let_go_goes_back_on_it_without_going_past(roll, answer):
    """Held on the spot for a second by a hand: the ball is learnt no other for it, and joins its path without going outside it."""
    seen, kf, way = [], BallKF(K), path("circle", 80.0, 1.8, 3.0, 12.0)
    kf.fit.add, add = lambda *a: (add(*a), seen.append((kf.t, kf.fit.now))), kf.fit.add
    p, _, _ = run(12.0, path=way, kf=kf, late=LATE, roll=roll, answer=answer, held=lambda t: 5.0 <= t < 6.0)
    before, after = (next(f for t, f in reversed(seen) if t < at) for at in (5.0, 6.5))
    assert (after.roll, after.answer) == (pytest.approx(before.roll, abs=10.0), pytest.approx(before.answer, abs=0.02))
    assert np.hypot(*p[round(6.0 / DT) :].T).max() < 88.0
    off = np.hypot(*(p - way.at(np.arange(len(p)) * DT)[0]).T)
    assert off[round(8.6 / DT) : round(9.0 / DT)].max() < 10.0


def test_a_ball_let_go_too_late_to_join_its_path_is_brought_to_its_end():
    p, _, _ = run(16.0, path=path("circle", 80.0, 1.8, 3.0, 12.0), late=LATE, held=lambda t: 9.0 <= t < 11.0)
    far = np.hypot(*p.T)
    assert far.max() < 90.0 and far[-round(0.5 / DT) :].max() < 3.0


@pytest.mark.parametrize(("size", "lap"), [(60.0, 1.8), (80.0, 1.8)])
def test_a_weak_ball_that_falls_behind_as_the_path_grows_is_caught_up_with_and_not_thrown_outward(size, lap):
    way = path("circle", size, lap, 3.0, 12.0)
    p, _, _ = run(9.0, path=way, late=LATE, roll=300.0, answer=0.74, load=lambda t: LEAN * toward(100))
    far, off = np.hypot(*p.T), np.hypot(*(p - way.at(np.arange(len(p)) * DT)[0]).T)
    assert far.max() < 1.25 * size and off[round(7.5 / DT) :].max() < 10.0


@pytest.mark.parametrize(
    "hand",
    [
        lambda t: 150.0 * toward(90 + math.degrees(150.0 / 60.0 * t)),
        lambda t: 150.0 * math.cos(3 * t) * toward(20),
        lambda t: 300.0 * math.cos(6 * t) * toward(20),
    ],
    ids=["round", "to and fro", "fast"],
)
def test_a_ball_rolled_by_a_hand_follows_its_path_after_no_worse_than_without_learning(hand):
    way = _circle(lap=1.8)
    hands = {"begins": 3.5, "start": (60.0, 0.0), "hand": lambda t: hand(t) if t < 3.0 else None}
    none, learnt = _off(way, BallKF(K, OFF), **hands), _off(way, BallKF(K), **hands)
    assert learnt[0] <= none[0] and learnt[1] <= none[1]
