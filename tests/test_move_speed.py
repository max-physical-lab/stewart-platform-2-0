"""The move verb's speed is one share (0,1] of the rig's budget on every rig (host/base/rigdata.py MOVE_SPEED). The crank's default is the old 7 deg/s
as a share of W = MOVE_PEAK_MAX, and `peak` (deg/s) is no part of the move verb (a script keeps it). The crank move is the one planner's
(host/rules/planning.py plan_move on CrankRig): the verb passes the share to the engine's start_move, and a dry move asks its move_plan."""

from types import SimpleNamespace
from typing import Any

import pytest

from host.cranklevel import rigverbs
from host.base.refused import Refused
from host.base.rigdata import MOVE_PEAK_MAX, MOVE_SPEED
from host.contract.verbtable import VERBS


def eng() -> tuple[Any, list]:
    calls = []

    def start_move(legs, th, speed, epoch):
        calls.append((legs, speed))

    return SimpleNamespace(start_move=start_move, move_plan=lambda legs, th, speed: (None, None, 2.0)), calls


def test_the_crank_default_reproduces_the_old_seven_degrees_per_second():
    assert MOVE_SPEED["crank-level"] * MOVE_PEAK_MAX == pytest.approx(7.0)
    assert MOVE_SPEED["platform"] == 0.6  # the Move page's slider (web/control/move.js: 60 %)


def test_a_crank_move_is_started_at_the_share_of_its_budget():
    e, calls = eng()
    rigverbs.move(e, {"target": 40.0, "legs": [0]}, 0)
    rigverbs.move(e, {"target": 40.0, "legs": [0], "speed": 0.5}, 0)
    assert calls == [([0], pytest.approx(7.0 / 15)), ([0], pytest.approx(0.5))]


def test_peak_is_no_part_of_the_move_verb():
    e, calls = eng()
    rigverbs.move(e, {"target": 40.0, "legs": [0], "peak": 3.0}, 0)  # ignored: the default share
    assert calls == [([0], pytest.approx(7.0 / 15))]


@pytest.mark.parametrize("speed", [0.0, -0.1, 1.5])
def test_a_speed_outside_the_share_is_refused_and_nothing_starts(speed):
    e, calls = eng()
    with pytest.raises(Refused, match="speed 0 < speed <= 1"):
        rigverbs.move(e, {"target": 40.0, "legs": [0], "speed": speed}, 0)
    assert calls == []


def test_a_dry_crank_move_is_planned_and_not_started():
    e, calls = eng()
    text = rigverbs.move(e, {"target": 40.0, "legs": [0], "dry": True}, 0)
    assert calls == [] and "planned" in text and "2.00 s" in text and "not started" in text


def test_the_move_verb_has_a_speed_share_and_no_peak():
    move = next(v for v in VERBS if v.type == "move" and v.action is None)
    spec = {a.name: a for a in move.args}
    assert spec["speed"].type == "num" and spec["speed"].optional and "peak" not in spec
