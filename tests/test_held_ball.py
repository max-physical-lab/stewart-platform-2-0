"""A ball that friction holds until the plate leans far, from the order to its target, on tests/ballbench.py's bench: the way waits for it, so it does
not set off with a tilt that takes it past, and the push on it grows until it goes."""

from __future__ import annotations

import math

import numpy as np
import pytest

from control.balancer import Balancer, ControlSpec
from control.balltests import CENTRE
from tests.ballbench import BALL, Bench


def lying(rig, xy, hold: float) -> Bench:
    """A ball that lies at `xy` until the plate pulls it by `hold` mm/s², under the law as REAL's crank bounds it (control/feasible.py)."""
    b = Bench(rig, drag=113.0, hold=hold)
    b.law = b.bal.policy = Balancer(BALL.k, (0.0, 0.0, 60.0), 19.511, ControlSpec())
    b.law.shape(31.5, 5773.0)
    b.p = np.array(xy, float)
    b.law.set_target(xy)
    b.run(1.0)
    assert math.dist(b.p, xy) < 1e-9
    return b


@pytest.mark.parametrize(
    ("x", "to", "hold", "past"),
    [(0.0, 90.0, 1000.0, 10.0), (0.0, 90.0, 1300.0, 15.0), (-20.0, 0.0, 1000.0, 35.0)],
    ids=["9 deg of lean", "12 deg", "9 deg, near its target"],
)
def test_a_held_ball_gets_to_its_target_and_not_far_past_it(
    rig_json, x: float, to: float, hold: float, past: float
) -> None:
    """Under a way that ran on without it, it came 120 and 145 mm out, past the rail (#1916). The nearer the less it may be pushed: it was left there."""
    b = lying(rig_json, (x, 0.0), hold)
    b.law.set_target((to, 0.0))
    b.run(2.0)
    assert max(x for _, x, _, _ in b.track) < to + past and math.dist(b.p, (to, 0.0)) < 10.0, b.p


def test_a_held_ball_is_pushed_off_at_the_speed_asked_for(rig_json) -> None:
    """Not at 375 mm/s for 300, and 154 mm out."""
    b = lying(rig_json, (-60.0, 0.0), 1000.0)
    b.law.throw(CENTRE, (300.0, 0.0))
    b.run(2.0)
    _, x, _, speed = np.array(b.track).T
    assert speed[np.argmax(x >= 0)] == pytest.approx(300.0, rel=0.15) and x.max() < 105.0, x.max()
