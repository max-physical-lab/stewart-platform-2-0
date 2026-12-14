"""control/gainest.py: the ball's acceleration gain read from frames (#1087), and what the law does with it (control/balancer.py regain)."""

from __future__ import annotations

import numpy as np
import pytest

from control.balancer import Balancer
from control.ctlkernel import tilt_pose
from control.gainest import G_HI, G_LO, GainEst

TICK, FRAME = 0.001, 1 / 120  # s: the host's tick, the camera's frame


def _roll(G, secs, seed=0, hold=0.1, amp=1000.0, bias=(40.0, -25.0), noise=0.5, est=None):
    """A ball accelerating G·g_t + bias under g_t held in random steps of `hold` s (mm/s², per axis), seen every FRAME with
    `noise` mm: the estimator fed as Balance feeds it (inputs each tick, frames at their exposure). amp 1000 mm/s² is ~6° of tilt, a
    balancing plate's swings; 300 at 0.05 s carries ~3 mm² a window, as much as the prior, and the read stays halfway."""
    rng = np.random.default_rng(seed)
    est = est or GainEst(0.645, 0.1, noise**2)
    x, v, g, t, nxt_g, nxt_f = np.zeros(2), np.zeros(2), np.zeros(2), 0.0, 0.0, 0.0
    b = np.asarray(bias, float)
    while t < secs:
        if t >= nxt_g:
            g, nxt_g = rng.uniform(-amp, amp, 2), nxt_g + hold
        a = G * g + b
        x, v, t = x + v * TICK + a * TICK**2 / 2, v + a * TICK, t + TICK
        est.input(t, g)
        if t >= nxt_f:
            est.frame(t, x + rng.normal(0, noise, 2))
            nxt_f += FRAME
        if np.abs(x).max() > 1e4:  # (keep the ball on a plate's scale: only the path's bends matter)
            x[:] = 0.0
    return est


@pytest.mark.parametrize("G", [0.47, 0.51, 0.60, 0.714])
def test_a_rolling_ball_s_gain_is_read_within_two_hundredths_in_four_seconds(G):
    est = _roll(G, 4.0)
    assert est.windows >= 8
    assert abs(est.G - G) < 0.02, est.G


def test_a_ball_that_does_not_move_says_nothing_and_the_prior_stands():
    est = GainEst(0.645, 0.1)
    for i in range(4000):
        t = i * TICK
        est.input(t, np.array([300.0 * np.sin(20 * t), 0.0]))
        if i % 8 == 0:
            est.frame(t, np.zeros(2))  # (stuck on its stiction: the tilt moves, the ball does not)
    assert est.windows == 0 and est.G == pytest.approx(0.645)


def test_a_steady_tilt_says_nothing_a_bias_would_not():
    est = _roll(0.51, 3.0, amp=0.0, bias=(400.0, 0.0))  # (g_t held at 0: the ball's bend is the bias's alone)
    assert est.windows == 0 and est.G == pytest.approx(0.645)


def test_the_gain_is_held_within_its_bounds_and_reset_goes_back_to_the_prior():
    est = _roll(0.2, 4.0)
    assert est.G == pytest.approx(G_LO)
    est.reset()
    assert est.G == pytest.approx(0.645) and est.windows == 0
    assert G_LO < 0.645 < G_HI
    with pytest.raises(ValueError):
        GainEst(0.645, 0.0)


def test_regain_leaves_the_plate_where_it_was_and_scales_the_bounds():
    law = Balancer(0.55, np.zeros(3), 20.0)
    law.shape(15.0, 2000.0)
    est = {"ok": True, "pos": np.array([30.0, -10.0]), "vel": np.zeros(2), "bias": np.zeros(2)}
    for i in range(50):
        law(i * 0.002, est)
    before = np.empty(6)
    tilt_pose(law.a[0], law.a[1], law.k, law.cone, law.c, before)
    cap, rate = law.a_cap, law.w_cap
    law.regain(1 / 0.51 - 1)
    after = np.empty(6)
    tilt_pose(law.a[0], law.a[1], law.k, law.cone, law.c, after)
    s = (1 + 0.55) * 0.51
    assert np.allclose(before, after, atol=1e-9)
    assert law.a_cap == pytest.approx(cap * s) and law.w_cap == pytest.approx(rate * s)
