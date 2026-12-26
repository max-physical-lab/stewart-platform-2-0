"""A push of the ball tests' mode H (control/balltests.py) on balls that do not roll as the law believes: one that friction holds, one that is not round. The
ball leads its run-up and is let go of at the speed asked (control/pointplan.py RunUp), whatever it takes to get it there; a ball that does not get there is
not pushed. On the bench of tests/ballbench.py, the law as quick to turn the plate as on the machine."""

from __future__ import annotations

import math
from dataclasses import replace

import numpy as np
import pytest

from control.balltests import BACK_S, PUSH_AT_S, PUSH_EVERY_S, REST_MM, START_S, program
from control.pointplan import LET_GO, LET_GO_MM
from evals import scenarios

from tests.ballbench import DT, Bench, played

# what holds a ball at rest where its run-up starts (mm/s²; the tennis ball: 440, none of 400 unknown balls of hw/ballsample.py over 700), and its
# share of the level's bumps
BALLS = {"held": (900.0, 0.0), "uneven": (0.0, 1.0), "held and uneven": (400.0, 1.0)}
# the bumps of an uneven ball (mm/s²), and what it may be given of the speed asked. H1: those bumps alone make 38 to 59 mm/s of its 50.
LEVELS = {"H1": (250.0, 0.9, 1.55), "H2": (400.0, 0.95, 1.4), "H4": (400.0, 0.95, 1.4), "H6": (400.0, 0.95, 1.4)}


def _pushed(rig_json, test: str, ball: str, seed: int) -> float:
    """The speed a ball leaves its push with, as a share of the speed asked; let go of in time and in its place."""
    (hold, uneven), bumps = BALLS[ball], LEVELS[test][0]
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
    assert 0 <= way[k] <= LET_GO_MM + 3.0, (seed, track[k])
    assert track[k, 0] - told[0][1] <= PUSH_EVERY_S - BACK_S, (seed, track[k])
    return float(track[k, 3] / asked)


@pytest.mark.parametrize("ball", BALLS)
@pytest.mark.parametrize("test", LEVELS)
def test_a_push_gives_any_ball_the_speed_asked_in_time(rig_json, test, ball):
    """The middle one of three pushes: about 1 in 50 rolls out of a hollow just before it is let go of and leaves 1.5 to 1.8 times as fast (360 seeds)."""
    shares = [_pushed(rig_json, test, ball, seed) for seed in (1, 4, 6)]
    _, least, most = LEVELS[test]
    assert least <= float(np.median(shares)) <= most, shares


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


@pytest.mark.parametrize("held_s", [0.5, 0.8])
def test_a_ball_a_hand_held_as_its_run_up_was_ended_is_not_shot_off_as_the_hand_lets_go(rig_json, held_s):
    """The run-up has asked for its speed all that time; the way home begins with the ball, which has none."""
    b = Bench(rig_json, drag=113.0, late=0.04)
    b.law.shape(31.5, 5400.0)
    told = played(b, program("H6", 1))
    b.run(START_S, lambda: bool(told))
    b.run(PUSH_AT_S - 0.1)
    b.hold = math.inf
    b.run(1.0, lambda: b.law.way is not None and b.law.way.thrown)
    b.run(held_s)
    assert b.law.way is not None and b.law.way.thrown and not b.v.any()
    b.bal.end()
    b.run(0.05)
    b.hold, at = 0.0, b.t
    b.run(3.0)
    after = np.array([x for x in b.track if x[0] >= at])
    assert np.hypot(after[:, 1], after[:, 2]).max() < 100.0 and after[:, 3].max() < 350.0


def test_the_simulated_machine_lets_go_of_its_ball_at_the_centre_and_logs_the_orders_on_the_runs_own_clock():
    p = program("H2", 1)
    p = replace(p, secs=5.0, targets=p.targets[:1], pushes=p.pushes[:1])
    _, log = scenarios.run({"kind": "test", "program": p, "level": (0.0, 0.0)}, "tennis", seed=1)
    (first, second), ((at, *v),) = log["told"], log["pushed"]
    assert first == (pytest.approx(log["began"], abs=0.01), *p.targets[0][1:])
    assert second == (pytest.approx(log["began"] + PUSH_AT_S, abs=0.01), 0.0, 0.0) and v == list(p.pushes[0][1:])
    k, asked = int(np.searchsorted(log["t"], at)), math.hypot(*v)
    past, speed = (float(log[x][k] @ v) / asked for x in ("pos", "vel"))
    assert -1.0 <= past <= LET_GO_MM and speed >= (LET_GO - 0.05) * asked, (past, speed)
