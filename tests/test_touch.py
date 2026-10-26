"""catching/touch.py: the planner's copy of the plant's touch (Routh–Coulomb on the rolling speed U), and its inversion."""

import math
from dataclasses import replace

import numpy as np
import pytest

from balance.ball import BALLS
from catching.impact import mirror
from catching.touch import bounce_normal, strike

GOLF, PING = BALLS["golf"], BALLS["pingpong"]


@pytest.mark.parametrize("deg", [0.0, 2.0, 6.0])
@pytest.mark.parametrize("vh", [0.0, 0.5, 1.0])
@pytest.mark.parametrize("mu", [0.005, 0.18])  # slid through, stuck
def test_strike_is_impact_mirror_when_the_tangential_restitution_is_zero(deg, vh, mu):
    """impact.mirror (planar, e_x 0, a plate at rest) is the same touch: v_out and U_out, n_x = −sin θ."""
    b = replace(GOLF, ex=0.0, mu=mu)
    th = math.radians(deg)
    ox, _, wr, _, _ = mirror(vh, 4.0, th, 0.0, b.restitution, mu, b.k)
    v, U = np.array([vh, 0.0]) * 1000, np.array([vh, 0.0]) * 1000 / (1 + b.k)
    out, U_out = strike(v, U, [-math.sin(th), 0.0], 4000.0, 0.0, b)
    assert out[0] == pytest.approx(float(ox) * 1000, abs=1e-6) and abs(out[1]) < 1e-9
    assert U_out[0] == pytest.approx((float(ox) + b.k * float(wr)) / (1 + b.k) * 1000, abs=1e-6)


@pytest.mark.parametrize("ball", [GOLF, PING])
def test_a_level_touch_leaves_u_and_takes_the_rest_of_the_speed_to_u_less_ex_of_the_slip(ball):
    v = np.array([500.0, -300.0])
    U = v / (1 + ball.k)
    out, U_out = strike(v, U, [0.0, 0.0], 4000.0, 100.0, ball)  # (the plate's own rise changes nothing sideways)
    assert U_out == pytest.approx(U, abs=1e-9)
    assert out == pytest.approx(U - ball.ex * (v - U), abs=1e-9)


@pytest.mark.parametrize("ball", [GOLF, PING])
def test_the_inversion_sends_the_ball_where_it_was_asked(ball):
    rng = np.random.default_rng(3)
    for _ in range(20):
        v = rng.uniform(-1000, 1000, 2)
        U = v / (1 + ball.k) + rng.uniform(-100, 100, 2)  # (a spin as well)
        want = rng.uniform(-300, 300, 2)
        vr = float(rng.uniform(1500, 6000))
        n = bounce_normal(want, v, U, vr, 0.0, ball)
        assert strike(v, U, n, vr, 0.0, ball)[0] == pytest.approx(want, abs=3.0)
        assert float(np.linalg.norm(n)) < 0.4


def test_friction_makes_the_tilt_push_less_than_the_frictionless_law_says():
    """golf: (1+e) − (1+e_x)·k/(1+k) = 1.486 against 1.8 per v_rel·n; and an arriving v_l is 69 % of itself after a level touch."""
    n = np.array([0.05, 0.0])
    gain = (strike([0.0, 0.0], [0.0, 0.0], n, 4000.0, 0.0, GOLF)[0][0] - 0.0) / (4000.0 * 0.05)
    assert gain == pytest.approx((1 + GOLF.restitution) - (1 + GOLF.ex) * GOLF.k / (1 + GOLF.k), rel=0.01)
    v = np.array([500.0, 0.0])
    assert strike(v, v / (1 + GOLF.k), [0.0, 0.0], 4000.0, 0.0, GOLF)[0][0] == pytest.approx(500 * 0.6857, rel=1e-3)
