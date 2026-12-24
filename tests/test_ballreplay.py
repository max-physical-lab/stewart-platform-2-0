"""bench/ballreplay.py: the replay's ball starts as the real one was — at rest, its rolling spring loaded."""

import math

import numpy as np

from bench.ballreplay import Scene
from core.rig import rig_of
from hw.ball import BALLS


def still(deg: float, laid: bool) -> float:
    """mm the tennis ball goes in 1 s from a rest on a plate leaning `deg` (a level plate, gravity leaning instead: `level`)."""
    rig = rig_of()
    d = {
        "pt": np.linspace(0, 1.5, 151),
        "pose": np.zeros((151, 6)),
        "center": np.array(rig["platform"]["center"], float),
    }
    ball = BALLS["tennis"]
    at = np.array([30.0, -20.0])
    xy = Scene(ball, rig).run(d, 0.0, np.linspace(0, 1, 101), at, np.zeros(2), (deg, 0.0), "new", laid=laid)
    return float(np.abs(xy - at).max())


def test_a_ball_at_rest_just_under_its_breakaway_tilt_stays():
    ball = BALLS["tennis"]
    assert (
        still(0.95 * math.degrees(math.atan(ball.breakaway / ball.radius)), True) < 0.5
    )  # started unloaded it walks off


def test_a_ball_that_has_just_stopped_stands_against_its_give():
    assert still(0.9, False) < 0.05  # (its give carries 1.0°; unloaded, the ball goes a millimetre before it does)
