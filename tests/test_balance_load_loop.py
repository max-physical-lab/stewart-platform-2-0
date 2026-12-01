"""control/load.py in the loop it is for: the balancer (control/balancer.py) on a ball the filter (control/estimator.py) follows
through the frames, with the load test beside the filter as host/session/modes.py Balance runs them; the plate is ideal (the pose asked
for is the pose it has), so what differs from the host is the input model's error, set here."""

import numpy as np
import pytest

from control.balancer import Balancer, ControlSpec
from control.estimator import BallKF, KFSpec, ball_accel
from control.load import Load

FPS, DT, SIGMA, K = 120.0, 1 / 800, 0.5, 0.4
LATENCY = 0.025


def _loop(wind, seconds, gain=1.0, p0=(0.0, 0.0), seed=0):
    """-> (t, x, on) per tick: the ball on a plate asked for what the balancer answers, `gain` × the acceleration the
    filter's model gives it, plus wind(t) mm/s²; the frames 120 fps, noise SIGMA, LATENCY late."""
    spec, rng = KFSpec(), np.random.default_rng(seed)
    kf, ld, bal = BallKF(K, spec), Load(spec), Balancer(K, (0.0, 0.0, 60.0), ControlSpec())
    p, v, t, pose, nf, hist, rows = np.array(p0, float), np.zeros(2), 0.0, np.zeros(6), 0, [], []
    while t < seconds:
        a = ball_accel(pose, K)  # the input the filter and the load test are told: the pose asked for
        kf.predict(t, a)
        ld.tick(t, a)
        while hist and hist[0][0] <= t - LATENCY:
            te, pe = hist.pop(0)
            xy = pe + rng.normal(0, SIGMA, 2)
            kf.correct(te, xy)
            assert kf.x is not None
            ld.frame(te, xy, kf.x[:, 2], kf.r)
        est = kf.state()
        if est["ok"] and (L := ld.held(t)) is not None:
            est["load"] = L
        pose = bal(t, est)
        acc = gain * ball_accel(pose, K) + wind(t)
        p, v, t = p + v * DT + acc * DT ** 2 / 2, v + acc * DT, t + DT
        if t >= nf / FPS:
            hist.append((t, p.copy()))
            nf += 1
        rows.append((t, p[0], ld.on))
    return np.array(rows, float)


@pytest.mark.parametrize("hold", [0.95, 1.2, 1.5])
def test_a_push_taken_over_while_it_acts_does_not_throw_the_ball_further_when_it_ends(hold):
    """The load is taken (a window of it) and let go ~0.2 s after it ends: the ball is then pushed the other way by the
    compensation still on, 14–18 mm here against 6 mm had it not been taken (the Monte Carlo's pushes, which end inside the
    window, are never taken). Bounded by what the push itself did: the excursion it put on the ball and the balancer pulled
    back from; and the ball settles."""
    end = 0.5 + hold
    r = _loop(lambda t: np.array([700.0, 0.0]) * (0.5 <= t < end), 5.0)
    during, after = r[(r[:, 0] > 0.5) & (r[:, 0] <= end), 1], r[r[:, 0] > end]
    if hold > 1.1:
        assert r[r[:, 2] > 0, 0].min() < end, "taken while it acts"
    assert -after[:, 1].min() < during.max(), (after[:, 1].min(), during.max())
    assert np.abs(r[r[:, 0] > end + 2.0, 1]).max() < 1.5


@pytest.mark.parametrize("wind,seed", [(800.0, 0), (800.0, 1), (1200.0, 0), (1200.0, 1)])
def test_a_taken_wind_stays_taken_while_the_ball_returns_from_25_mm_with_the_input_model_3_percent_off(wind, seed):
    """The input the filter is told (the pose asked for) gives the ball 1.03 × the acceleration: the windows that hold the
    return are no quadratic to a few percent. Taken, the load stays (fit's `need`: the hinge test is for taking it)."""
    r = _loop(lambda t: np.array([wind, 0.0]), 8.0, gain=1.03, p0=(25.0, 0.0), seed=seed)
    on = r[:, 2] > 0
    first = r[on, 0].min()
    assert first < 1.3 and on[r[:, 0] > first].all(), "taken once, and it stays"
    assert np.abs(r[r[:, 0] > 5.0, 1]).max() < 2.0
