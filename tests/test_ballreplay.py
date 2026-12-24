"""bench/ballreplay.py: the replay's ball starts as the real one was — at rest, its rolling spring loaded."""

import math

import numpy as np

from bench.ballreplay import Scene
from core.rig import rig_of
from hw.ball import BALLS


def test_a_ball_at_rest_just_under_its_breakaway_tilt_stays():
    rig, ball = rig_of(), BALLS["tennis"]
    tilt = 0.95 * math.degrees(
        math.atan(ball.breakaway / ball.radius)
    )  # on a level plate gravity leans instead (`level`)
    d = {
        "pt": np.linspace(0, 1.5, 151),
        "pose": np.zeros((151, 6)),
        "center": np.array(rig["platform"]["center"], float),
    }
    xy = Scene(ball, rig).run(d, 0.0, np.linspace(0, 1, 101), np.zeros(2), np.zeros(2), (tilt, 0.0), "new", laid=True)
    assert np.abs(xy).max() < 0.5, np.abs(
        xy
    ).max()  # mm; started unloaded it walks off (it held only to 2.08° of 2.39°)
