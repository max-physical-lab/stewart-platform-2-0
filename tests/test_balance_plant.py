"""The plant (balance/plant.py) against independent references (balance/validate.py).

Platform: the JS sim fed the same F5 stream moves the same way, to well
under its own tracking error (~0.5 mm in sway). Ball: analytic rolling, the
restitution it was given, and rest. Needs the built assets and node.
"""

import pytest

from balance.ball import BALLS
from balance.validate import SCENARIOS, bounce, cross_check, rest, roll

FLOOR = [0.02] * 3 + [0.01] * 3  # mm, deg: axes a scenario barely moves


@pytest.mark.parametrize("scenario", SCENARIOS)
def test_plant_moves_as_the_js_sim(scenario, rig_json):
    r = cross_check(scenario)
    for k, (err, amp) in enumerate(zip(r["err_max"], r["amp"])):
        assert err <= max(0.01 * amp, FLOOR[k]), (scenario, k, err, amp)


@pytest.mark.parametrize("ball", BALLS)
def test_ball_rolls_at_the_analytic_rate(ball):
    r = roll(ball)
    assert r["tilt"] == pytest.approx(5.0, abs=0.01)  # the servos hold the tilt
    assert r["a"] == pytest.approx(r["want"], rel=0.01)


@pytest.mark.parametrize("ball", BALLS)
def test_ball_bounces_near_its_restitution(ball):
    r = bounce(ball)
    # the golf ball (46 g) loses a little more to the servo-held plate
    assert r["e"] == pytest.approx(r["target"], abs=0.04)


@pytest.mark.parametrize("ball", BALLS)
def test_ball_stays_at_rest_on_the_level_plate(ball):
    r = rest(ball)
    assert r["drift"] < 0.05 and abs(r["gap"]) < 0.01
