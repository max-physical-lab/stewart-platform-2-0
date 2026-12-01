"""The ball's MuJoCo body (plant/ballbody.py add_ball) builds a free body beside the world body."""

import mujoco

from hw.ball import BALLS
from plant.ballbody import add_ball


def test_the_ball_still_builds_its_mujoco_body_when_asked():
    spec = mujoco.MjSpec()
    add_ball(spec, BALLS["golf"])
    assert spec.compile().nbody == 2  # world + ball
