"""A push of the ball tests' mode H (control/balltests.py) on balls that do not roll as the law believes: one that friction holds, one that is not round. The
ball leads its run-up and is let go of at the speed asked (control/pointplan.py RunUp), whatever it takes to get it there; a ball that does not get there is
not pushed. On the bench of tests/test_ballplay.py, the law as quick to turn the plate as on the machine."""

from __future__ import annotations

import math

import numpy as np
import pytest

from control.balltests import BACK_S, PUSH_AT_S, PUSH_EVERY_S, REST_MM, START_S, program
from control.pointplan import LET_GO_MM

from tests.test_ballplay import DT, Bench, played

# what holds a ball at rest where its run-up starts (mm/s²; 1200: more than the feedback alone leans the plate to at 100 mm/s), and its share of the
# level's bumps
BALLS = {"held": (1200.0, 0.0), "uneven": (0.0, 1.0), "held and uneven": (400.0, 1.0)}
# the bumps of an uneven ball (mm/s²), and what it may be given of the speed asked. H1: those bumps alone make 38 to 59 mm/s of its 50, and less than
# 0.75 is no push for the judge (host/base/ballmarks.py PUSH_MIN).
LEVELS = {"H1": (250.0, 0.75, 1.6), "H2": (400.0, 0.8, 1.2), "H4": (400.0, 0.8, 1.2), "H6": (400.0, 0.8, 1.2)}


@pytest.mark.parametrize("ball", BALLS)
@pytest.mark.parametrize("test", LEVELS)
@pytest.mark.parametrize("seed", [1, 4, 6])
def test_a_push_gives_any_ball_the_speed_asked_in_time(rig_json, test, ball, seed):
    (hold, uneven), (bumps, least, most) = BALLS[ball], LEVELS[test]
    b = Bench(rig_json, drag=113.0, bumps=uneven * bumps)
    b.law.shape(31.5, 5400.0)
    told = played(b, program(test, seed))
    b.run(START_S, lambda: bool(told))
    b.run(PUSH_AT_S - 0.1)
    b.hold = hold
    b.run(PUSH_EVERY_S - PUSH_AT_S)
    ((_, at, *v),) = (x for x in told if x[0] == "push")
    track, asked = np.array(b.track), math.hypot(*v)
    way = track[:, 1:3] @ v / asked
    k = int(np.argmax((track[:, 0] >= at - DT / 2) & (way >= 0)))
    assert 0 <= way[k] <= LET_GO_MM + 3.0 and least <= track[k, 3] / asked <= most, (track[k], asked)
    assert track[k, 0] - told[0][1] <= PUSH_EVERY_S - BACK_S


def test_a_ball_that_no_lean_moves_from_its_run_up_is_not_pushed_and_the_next_one_is(rig_json):
    b, p = Bench(rig_json, drag=113.0), program("H3", 0)
    told = played(b, p)

    def pushes() -> list[tuple]:
        return [x[2:] for x in told if x[0] == "push"]

    b.run(START_S, lambda: bool(told))
    b.run(PUSH_EVERY_S + PUSH_AT_S - 0.1)
    assert pushes() == [p.pushes[0][1:]]
    b.hold = math.inf
    b.run(2.5)
    assert b.law.way is None and not b.v.any() and len(pushes()) == 1
    b.hold = 0.0
    b.run(PUSH_EVERY_S + BACK_S)
    assert pushes() == [p.pushes[0][1:], p.pushes[2][1:]] and told[-1][1] - told[0][1] > 2 * PUSH_EVERY_S + PUSH_AT_S
    assert float(np.hypot(*b.p)) <= REST_MM
