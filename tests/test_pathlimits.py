"""evals/pathlimits.py: how fast the ball can go round before each bound of the machine or of our own rules ends it."""

import math
import re
from pathlib import Path

import pytest

from control.balancer import ControlSpec
from evals.pathlimits import CONE, Bench
from host.rules.dynamics import Dynamics
from host.safety.accel import V_BALANCE

CORE = Path(__file__).parents[1] / "rtcore/crates/sp2-core/src"


@pytest.fixture(scope="module")
def bench() -> Bench:
    return Bench("tennis", ControlSpec())


def test_the_cone_ends_a_circle_where_its_acceleration_is_all_the_cone_gives(bench):
    lap, speed = bench.fastest("circle", 80.0)[CONE]
    assert lap == pytest.approx(2 * math.pi * math.sqrt(80.0 / bench.law.a_cap), abs=2e-3)
    assert speed == pytest.approx(math.sqrt(80.0 * bench.law.a_cap), rel=3e-3)


def test_our_own_bounds_end_a_circle_before_the_machine_does(bench):
    ends = bench.fastest("circle", 100.0)
    speeds = [ends[b][1] for b in ("tilt rate", "board's jump guard", CONE)]
    assert speeds == sorted(speeds) and speeds[0] < 0.85 * speeds[2], "what mode F's levels past the 13th are set by"
    assert {b for b, x in ends.items() if x is None} == {
        "grip",
        "motor speed",
        "crank acceleration",
        "change of the tilt rate",
    }


def test_the_tilt_rate_that_ends_a_circle_is_the_one_the_law_keeps_to_at_its_tilt(bench):
    lap, _ = bench.fastest("circle", 80.0)["tilt rate"]
    w = 2 * math.pi / lap
    assert 80.0 * w**3 == pytest.approx(bench.law.rate_at(80.0 * w**2, 0.0), rel=5e-3)


def test_a_lap_at_a_bound_uses_all_of_it_and_a_quicker_one_more(bench):
    lap = bench.fastest("figure8", 60.0)["tilt rate"][0]
    assert bench.uses("figure8", 60.0, lap)[1]["tilt rate"] == pytest.approx(1.0, abs=0.01)
    assert bench.uses("figure8", 60.0, 0.9 * lap)[1]["tilt rate"] > 1.1
    assert list(bench.uses("circle", 60.0, 0.5)[1]) == [CONE], "past the cone nothing else is asked"


def test_the_fastest_crank_of_a_balance_is_the_daemons():
    def const(file: str, name: str) -> float:
        found = re.search(rf"const {name}: f64 = ([\d.]+)", (CORE / file).read_text())
        assert found is not None, name
        return float(found[1])

    jump, longest = const("safety/accel.rs", "JUMP_PER_TICK_RAD"), const("tag_grid.rs", "FILTER_DT_MAX_S")
    ramp = math.degrees(const("safety/level.rs", "RAMP"))
    assert V_BALANCE == pytest.approx(jump / longest - 2 * ramp, rel=1e-12)
    for motor, balance in ((937.5, V_BALANCE), (50.0, 50.0)):  # (a motor slower than that would be the bound)
        planner = object.__new__(type("Slow", (Dynamics,), {"crank_speed_max": motor}))
        assert planner.balance_speed_max == balance
