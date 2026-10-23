"""catching/offtick.py: the worker's round trip ("proc") is Catch's own plan, bit for bit (the same trial, the same
log), and its stats count what came back."""

import numpy as np

from balance.ball import BALLS
from catching.frontier import release
from catching.steer import SteerCatch
from catching.trial import run

CASE = {"xy": [40.0, 0.0], "height": 300.0, "v": [0.0, 0.0, 0.0]}


def test_the_round_trip_is_the_plan_made_on_the_tick():
    def trial(planner: str):
        return run(CASE, "golf", BALLS["golf"], seed=3, level=(0.6, -0.4), duration=0.8, catch=SteerCatch, planner=planner)

    m0, a = trial("tick")
    m1, b = trial("proc")
    np.testing.assert_array_equal(a["log"], b["log"])
    assert [e["t"] for e in a["events"]] == [e["t"] for e in b["events"]]
    assert m1["plans"] == m0["plans"] > 0 and m1["late"] == m1["stale"] == m1["busy"] == 0
    assert m1["planner"] == "proc" and m1["step_us_max"] > 0


def test_a_throw_steered_on_through_carry_is_the_plan_made_on_the_tick():
    """A thrown ball (h 100, 500 mm/s tangential: catching/frontier.py release) whose aims carry the tilt on and start
    EARLY: the worker's round trip still the tick's plan, bit for bit, its steer counts (sent back) the same."""
    case = release({"h": 100.0, "r": 80.0, "phi": 0.0, "vh": 500.0, "psi": 90.0})

    def trial(planner: str):
        return run(case, "golf", BALLS["golf"], seed=3, level=(0.6, -0.4), duration=1.0, catch=SteerCatch, planner=planner)

    m0, a = trial("tick")
    m1, b = trial("proc")
    np.testing.assert_array_equal(a["log"], b["log"])
    assert m0["counts"]["steer_carries"] > 0 and m0["counts"]["steer_early_aims"] > 0
    assert m1["counts"] == m0["counts"] and m1["late"] == m1["stale"] == m1["busy"] == 0
