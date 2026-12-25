"""control/reference.py Path and control/balancer.py set_path: a path's derivatives, its start and end at rest, its limits, and the law that follows it and
leaves it (an ideal plate: the ball's acceleration is the law's own state)."""

import dataclasses
import inspect
import json
import math

import numpy as np
import pytest

from control.balltests import OFF_MM, program
from control.balancer import Balancer, ControlSpec
from control.reference import SHAPES, Infeasible, Path, asks, check, path
from core.angle import DEG
from core.units import G_MM
from host.base.balljudge import judge
from host.safety.accel import A_PLAN, V_BALANCE
from hw.ball import BALLS
from kin.crank import CrankIK
from plant.ballbody import pivot
from plant.plant import Plant
from tests.estimates import ball_at, no_ball

PIVOT = (0.0, 0.0, 60.0)


def of(
    shape: str = "circle", size: float = 40.0, lap: float = 2.5, ramp: float = 2.5, duration: float = 9.0, **kw
) -> Path:
    return path(shape, size, lap, ramp, duration, **kw)


HANDLED = {
    "back": of("figure8").back(4.0, 1.0),
    "stop": of("irregular", seed=3).stop(4.0, 5.0, 0.8),
    "change": of("circle").change(4.0, 1.2, of("figure8").terms, 3.0).back(6.0, 0.5),
    "kick": of("circle").kick(4.0, 1.0, 120.0, -50.0).kick(6.0, 0.6, 0.0, 90.0),
}


@pytest.mark.parametrize("p", [*(of(x, seed=3, turn=0.7) for x in SHAPES), *HANDLED.values()], ids=[*SHAPES, *HANDLED])
def test_a_paths_speed_and_acceleration_are_those_of_its_position(p):
    h = 1e-5
    t = np.linspace(0.05, 8.95, 200)  # growing, at its size and shrinking
    (r, v, a), (rp, vp, _), (rm, vm, _) = p.at(t), p.at(t + h), p.at(t - h)
    assert np.abs((rp - rm) / (2 * h) - v).max() < 1e-4 and np.abs((vp - vm) / (2 * h) - a).max() < 1e-3
    for i in (
        0,
        77,
        199,
    ):  # one time alone is as in an array (but for the last bits: Linux's matrix library adds up one row in another order than many)
        assert all(
            np.allclose(one, many[i], rtol=0, atol=1e-9) for one, many in zip(p.at(t[i]), (r, v, a), strict=True)
        )


@pytest.mark.parametrize("shape", list(SHAPES))
def test_a_path_starts_and_ends_at_rest_on_the_centre_with_no_step_in_its_jerk(shape):
    p = of(shape, seed=3)
    for t in (-1.0, 0.0, 9.0, 12.0):
        assert not any(x.any() for x in p.at(t))
    t = np.arange(-0.1, 9.1, 1e-3)
    jerk = np.gradient(p.at(t)[2], 1e-3, axis=0)
    step = np.diff(jerk, axis=0)
    assert np.hypot(step[:, 0], step[:, 1]).max() < 0.02 * np.hypot(jerk[:, 0], jerk[:, 1]).max()


def test_the_shapes_are_what_they_are_called_and_their_size_is_the_farthest_they_go():
    t = np.linspace(2.5, 5.0, 401)  # a lap at the full size
    th = 2 * math.pi * t / 2.5
    assert np.allclose(of("circle").at(t)[0], 40 * np.stack([np.cos(th), np.sin(th)], -1), atol=1e-3)
    assert np.allclose(of("figure8").at(t)[0], 40 * np.stack([np.sin(th), np.sin(2 * th) / 2], -1), atol=1e-3)
    for shape in SHAPES:
        assert np.hypot(*of(shape, seed=5).at(t)[0].T).max() == pytest.approx(40.0, abs=0.01)
    assert of("irregular", seed=5) == of("irregular", seed=5) != of("irregular", seed=6)


def test_a_turned_path_is_the_same_path_turned():
    t = np.linspace(0.0, 9.0, 300)
    turn = np.array([[0.0, 1.0], [-1.0, 0.0]])  # (rows: a quarter turn to the left)
    for a, b in zip(of("figure8").at(t), of("figure8", turn=math.pi / 2).at(t), strict=True):
        assert np.allclose(a @ turn, b, atol=1e-2)


@pytest.mark.parametrize(
    ("bad", "match"),
    [
        ({"shape": "square"}, "one of circle"),
        ({"lap": 0.0}, "lap"),
        ({"ramp": 4.6}, "half"),
        ({"ramp": 0.0}, "ramp"),
        ({"ramp": 1e-3}, "0.04 <= ramp"),  # (grown between two samples of the check, which would see none of it)
        ({"size": math.nan}, "finite"),
        ({"duration": math.inf}, "finite"),
    ],
)
def test_what_makes_no_path_is_refused(bad, match):
    with pytest.raises(ValueError, match=match):
        of(**bad)


def test_a_path_taken_back_goes_the_way_it_came():
    p = of("figure8").back(4.0, 1.0)
    for d in (0.5, 1.0, 1.4):
        assert np.allclose(p.at(4.0 + d)[0], of("figure8").at(4.0 - d)[0], atol=1e-3)
        assert np.allclose(p.at(4.0 + d)[1], -of("figure8").at(4.0 - d)[1], atol=1e-2)
    assert np.array_equal(p.at(3.49)[0], of("figure8").at(3.49)[0])


def test_a_path_stopped_rests_where_it_was_and_goes_on_from_there():
    p, whole = of("figure8").stop(4.0, 5.5, 0.6), of("figure8")
    for t in (4.31, 4.75, 5.19):
        assert np.allclose(p.at(t)[0], whole.at(4.0)[0], atol=1e-3) and np.allclose(p.at(t)[1:], 0.0, atol=1e-6)
    for t in (5.81, 6.4):
        assert all(np.allclose(a, b, atol=1e-2) for a, b in zip(p.at(t), whole.at(t - 1.5), strict=True))


def test_a_path_is_taken_back_or_stopped_on_the_curve_it_went_over_to_last():
    whole = of("circle").change(3.0, 0.6, of("figure8").terms, 3.0)
    back, stop = whole.back(5.0, 0.4), whole.stop(5.0, 5.8, 0.4)
    for d in (0.3, 1.0):
        assert np.allclose(back.at(5.0 + d)[0], whole.at(5.0 - d)[0], atol=1e-3)
    assert np.allclose(stop.at(5.4)[0], whole.at(5.0)[0], atol=1e-3)
    assert np.allclose(stop.at(6.4)[0], whole.at(5.6)[0], atol=1e-3)


def test_a_path_changed_goes_over_to_the_other_curve():
    p, other = of("circle").change(4.0, 1.0, of("figure8").terms, 3.0), of("figure8", lap=3.0)
    assert np.array_equal(p.at(3.49)[0], of("circle").at(3.49)[0]) and np.allclose(p.at(4.51)[0], other.at(4.51)[0])
    assert np.allclose(p.at(4.0)[0], (of("circle").at(4.0)[0] + other.at(4.0)[0]) / 2)


def test_a_kick_is_a_run_up_that_leaves_the_path_at_its_speed():
    p, plain = of("circle").kick(5.0, 1.0, 120.0, -50.0), of("circle")
    t = np.linspace(0.0, 9.0, 901)
    off = p.at(t)[0] - plain.at(t)[0]
    assert not off[(t <= 4.0) | (t >= 5.0)].any(), "the path itself goes on without it"
    way = off @ np.array([120.0, -50.0]) / 130.0
    assert way[(t > 4.0) & (t < 5.0)].max() < 0.0 and way.min() == pytest.approx(-20.7, abs=0.1), "a run-up from behind"
    now = [a - b for a, b in zip(p.at(5.0 - 1e-9), plain.at(5.0 - 1e-9), strict=True)]
    assert np.allclose(now[:2], [[0.0, 0.0], [120.0, -50.0]], atol=1e-3) and np.allclose(now[2], 0.0, atol=1e-2)
    assert np.array_equal(p.at(t, kicked=False)[0], plain.at(t)[0])


def test_every_kick_of_a_path_leaves_it_at_its_own_speed():
    p = HANDLED["kick"]
    assert len(p.kicks) == 2
    for k in p.kicks:
        assert np.allclose(p.at(k.at - 1e-9)[1] - p.at(k.at - 1e-9, kicked=False)[1], (k.vx, k.vy), atol=1e-3)


@pytest.mark.parametrize("name", list(HANDLED))
def test_a_handled_path_is_read_back_from_its_tape(name):
    kept = json.loads(json.dumps(dataclasses.asdict(HANDLED[name])))
    assert Path.from_dict(kept) == HANDLED[name]


def test_a_path_kept_before_it_could_be_handled_is_read_back():
    kept = dataclasses.asdict(of())
    assert Path.from_dict({k: v for k, v in kept.items() if k not in ("changes", "kicks")}) == of()


def test_check_refuses_a_path_the_plate_cannot_give_with_the_numbers():
    most = asks(of())
    steady = (2 * math.pi / 2.5) ** 2 * 40.0  # ω²R, the acceleration of the full-size circle
    assert steady <= most["accel"] <= 1.25 * steady and most["reach"] == pytest.approx(40.0, abs=0.01)
    assert most["speed"] == pytest.approx(math.sqrt(steady * 40.0), rel=0.15)
    check(of(), 1369.0, 40.0)
    with pytest.raises(Infeasible, match=r"asks 2\d\d\d mm/s² of acceleration, more than the tilt cap gives \(1369\)"):
        check(of(size=60.0, lap=1.0), 1369.0, 100.0)
    with pytest.raises(Infeasible, match=r"asks 40 mm from the centre, past the reach \(39\.98\)"):
        check(of(), 1369.0, 39.98)


@pytest.mark.parametrize("at", [1.0, 4.5, 8.0])
def test_check_reads_the_path_from_its_start_to_its_end(at):
    p = of(ramp=0.5)
    check(p, 2000.0, 60.0)
    with pytest.raises(Infeasible, match="past the reach"):
        check(p.stop(at, at + 0.2, 0.2).change(at + 0.1, 0.1, ((0, 61.0, 0.0),), 2.5), 1e6, 60.0)
    with pytest.raises(Infeasible, match="tilt cap"):
        check(p.kick(at, 0.2, 100.0, 0.0), 2000.0, 60.0)


def test_check_refuses_a_path_that_is_no_number():
    with pytest.raises(Infeasible, match="asks nan mm"):
        check(of().kick(4.0, 1.0, math.nan, 0.0), 1369.0, 100.0)


@pytest.mark.parametrize("over", [-1.0, 0.0, 1e-4, 0.039, math.nan])
def test_a_handling_too_short_for_the_check_to_see_is_no_path(over):
    with pytest.raises(ValueError, match="over at least 0.04 s"):
        of().change(4.0007, over, ((0, 30.0, 30.0),), 2.5)
    with pytest.raises(ValueError, match="over at least 0.04 s"):
        of().kick(4.0007, over, 400.0, 0.0)


@pytest.mark.parametrize("at", [-0.1, 9.1, math.nan])
def test_a_handling_that_is_not_on_the_path_is_refused(at):
    with pytest.raises(ValueError, match="on the path"):
        of().change(at, 0.8, ((0, 30.0, 30.0),), 2.5)
    with pytest.raises(ValueError, match="on the path"):
        of().kick(at, 0.8, 100.0, 0.0)


def test_the_check_sees_the_most_that_the_shortest_handling_asks():
    for p, near in (
        (of().change(4.0007, 0.04, ((0, 30.0, 30.0),), 2.5), 4.0),
        (of().kick(4.0007, 0.04, 400.0, 0.0), 4.0),
        (of(ramp=0.04), 0.05),
    ):
        most = np.hypot(*p.at(np.linspace(near - 0.05, near + 0.05, 20001))[2].T).max()
        assert asks(p)["accel"] == pytest.approx(most, rel=0.02)


@pytest.mark.parametrize(("terms", "lap"), [(((1, math.nan, 0.0),), 2.0), (((1, 30.0, 0.0),), math.nan), ((), 2.0)])
def test_a_curve_that_is_no_finite_number_is_refused_wherever_it_comes_on_the_path(terms, lap):
    with pytest.raises(ValueError, match="finite"):
        of().change(4.0, 1.0, terms, lap)


def _law(k: float = 0.4, plan: float = 0.5) -> Balancer:
    """A law on a 12° cone shaped as the bound one was before 12-14 (ω 15 rad/s, r of 66°/s): the paths here are within it."""
    law = Balancer(k, PIVOT, 12.0, ControlSpec(plan=plan))
    law.shape(15.0, G_MM / (1 + k) * 66.0 * DEG)
    return law


class Plate:
    """The ball on an ideal plate under `law`: its acceleration is the law's state a, `late` s after (no camera, no bias)."""

    DT = 1e-3

    def __init__(self, law: Balancer, p=(0.0, 0.0), late: float = 0.0):
        self.law, self.t, self.p, self.v = law, 0.0, np.array(p, float), np.zeros(2)
        self.asked = [np.zeros(2)] * round(late / self.DT)

    def run(self, until: float, seen: bool = True) -> np.ndarray:
        """The ball's distance (mm) from where the law has it be, each tick to `until`."""
        off = []
        while self.t < until - 1e-9:
            self.law(self.t, ball_at(self.p, self.v) if seen else no_ball())
            off.append(math.dist(self.p, self.law.goal(self.t)))
            self.asked.append(self.law.a)
            self.v = self.v + self.asked.pop(0) * self.DT
            self.p = self.p + self.v * self.DT
            self.t += self.DT
        return np.array(off)


@pytest.mark.parametrize(("shape", "lap"), [("circle", 4.0), ("figure8", 4.0), ("irregular", 8.0)])
def test_the_law_follows_a_path_to_its_end_and_rests_the_ball_there(shape, lap):
    """The laps: the fastest vector of each turns no faster than a fifth of the shaper's 15 rad/s (the lead makes up for its lag to first order in that)."""
    law = _law()
    plate = Plate(law)
    law.set_path(of(shape, lap=lap, duration=12.0, seed=1), 0.0)
    assert plate.run(12.0).max() < 0.7  # mm: the feedback's own error on the ideal plate
    plate.run(12.5)
    assert law.path is None and law.way is None and np.array_equal(law.goal(plate.t), (0.0, 0.0))
    assert math.hypot(*plate.p) < 0.5 and math.hypot(*plate.v) < 2.0


@pytest.mark.parametrize("name", ["back", "stop", "change"])
def test_the_law_takes_the_ball_along_a_path_that_is_handled(name):
    p = {
        "back": of(lap=4.0).back(4.0, 1.5),
        "stop": of(lap=4.0).stop(4.0, 5.5, 1.5),
        "change": of(lap=4.0).change(4.0, 1.5, of("figure8").terms, 5.0),
    }[name]
    law = _law()
    plate = Plate(law)
    law.set_path(p, 0.0)
    assert plate.run(9.0).max() < 1.5


def test_a_kick_leaves_the_law_to_bring_the_ball_back_to_its_path():
    law = _law()
    plate = Plate(law)
    p = of(lap=4.0).kick(5.0, 1.2, 80.0, 0.0)
    law.set_path(p, 0.0)
    plate.run(5.0)
    assert (plate.v - p.at(5.0)[1])[0] == pytest.approx(80.0, rel=0.1) and math.dist(plate.p, p.at(5.0)[0]) < 3.0
    off = plate.run(8.0)
    assert 5.0 < off.max() < 25.0 and off[1200:].max() < 1.0


def test_the_law_leads_the_path_by_what_the_drives_lag():
    off = []
    for lag in (0.03, 0.0):
        law = _law()
        law.lag = lag
        plate = Plate(law, late=0.03)
        law.set_path(of(size=60.0, lap=3.0), 0.0)
        off.append(plate.run(9.0).max())
    assert off[0] < 1.0 < 2.0 < off[1], off


def test_the_law_waits_at_the_start_of_a_path_that_is_to_begin_later():
    law = _law()
    plate = Plate(law, (5.0, 0.0))
    p = of()
    law.set_path(p, 1.0)
    plate.run(1.0)
    assert math.hypot(*plate.p) < 0.5 and np.array_equal(law.goal(0.5), (0.0, 0.0))
    plate.run(4.0)
    assert np.array_equal(law.goal(4.0), p.at(3.0)[0]) and math.dist(plate.p, p.at(3.0)[0]) < 0.5


def test_a_path_told_on_the_way_to_a_target_is_followed():
    """The way is dropped: walked on, it would stand in force at its end, and the path never followed (#1921)."""
    law = _law()
    plate = Plate(law, (60.0, 0.0))
    law.set_target((-20.0, 10.0))
    plate.run(0.2)
    assert law.way is not None and law.path is None
    law.set_path(of(lap=4.0), 0.2)
    assert plate.run(6.0)[-1000:].max() < 0.5
    plate.run(10.0)
    assert np.array_equal(law.goal(10.0), (0.0, 0.0)) and math.hypot(*plate.p) < 0.5, "at rest where the path ended"


def test_a_target_told_on_a_path_goes_on_from_the_paths_own_motion():
    """Begun anew from the ball it would drop the speed the ball has, and the feedback has all of it to undo (control/pointplan.py onward)."""
    p, law = of(size=60.0, lap=4.0), _law()
    plate = Plate(law)
    law.set_path(p, 0.0)
    plate.run(4.0)
    law.set_target((-20.0, 10.0))
    assert law.path is None and np.array_equal(law.goal(4.0), (-20.0, 10.0))
    plate.run(4.001)
    way = law.way
    assert way is not None and law.path is None
    assert np.allclose(way.at(0.0)[:2], p.at(4.0)[:2], atol=1e-6) and np.allclose(
        way.at(0.0)[2], p.at(4.0)[2], atol=1e-6
    )
    plate.run(6.0)
    assert math.dist(plate.p, (-20.0, 10.0)) < 1.0


def test_the_target_a_path_ends_at_told_on_the_path_ends_it_now():
    """The centre, where the path will end: another order, not the same one again."""
    law = _law()
    plate = Plate(law)
    law.set_path(of(), 0.0)
    plate.run(3.0)
    law.set_target((0.0, 0.0))
    plate.run(4.5)
    assert law.path is None and math.hypot(*plate.p) < 1.0


def test_a_throw_told_on_a_path_ends_it_and_a_path_told_over_a_throw_ends_that():
    p, law = of(size=40.0, lap=4.0), _law()
    plate = Plate(law)
    law.set_path(p, 0.0)
    plate.run(1.0)
    law.throw((0.0, 0.0), (100.0, 0.0))
    plate.run(1.001)
    assert law.path is None and law.way is not None and law.way.thrown
    law.throw((0.0, 0.0), (0.0, 100.0))
    law.set_path(p, 1.001)
    assert law.path is p and law.thrown is None
    plate.run(1.1)
    assert law.path is p


def test_without_a_planner_a_target_still_ends_the_path():
    law = _law(plan=0.0)
    plate = Plate(law)
    law.set_path(of(), 0.0)
    plate.run(3.0)
    law.set_target((10.0, 0.0))
    plate.run(3.001)
    assert law.way is None and law.path is None


def test_a_ball_lost_and_found_goes_on_along_the_path():
    """The path is an order: a ball the camera forgot is asked for where the path is by then."""
    law = _law()
    plate = Plate(law)
    law.set_path(of(size=30.0, lap=4.0), 0.0)
    plate.run(3.0)
    plate.run(3.3, seen=False)
    assert law.path is not None
    assert plate.run(6.0)[-1000:].max() < 0.5


def test_a_ball_found_after_its_path_has_ended_is_fetched_by_a_way():
    law = _law()
    plate = Plate(law)
    law.set_path(of(), 0.0)
    plate.run(8.0)
    plate.run(9.2, seen=False)
    plate.p, plate.v = np.array([50.0, 0.0]), np.zeros(2)
    plate.run(9.202)
    assert law.way is not None and np.allclose(law.way.at(0.0)[0], (50.0, 0.0), atol=0.1)


def test_a_paths_check_by_the_law_is_against_its_own_limits():
    law = _law()
    law.check_path(of(), reach=100.0)
    for bad, match in ((of(size=60.0, lap=1.0), "acceleration"), (of(size=101.0, lap=8.0), "reach")):
        with pytest.raises(Infeasible, match=match):
            law.check_path(bad, reach=100.0)
    law.shape(15.0, 100.0)
    # past its rate, not refused: the plate keeps to it, and the ball falls behind
    law.check_path(of(), reach=100.0)


def test_the_law_is_led_by_one_way_and_following_has_no_switch():
    """#1341: the unfed baseline was an experiment, not a mode; a path is one of the law's ways, not a state beside them."""
    assert list(inspect.signature(Balancer.set_path).parameters) == ["self", "path", "t0"]
    law = _law()
    law.set_path(of(), 0.0)
    assert law.way is law.path and not [name for name in vars(law) if name.startswith("ref")]


@pytest.fixture(scope="module")
def bound_law() -> Balancer:
    """The law bound to a tennis machine's cranks, as the hub binds it (tests/test_balance_feasible.py setup)."""
    p = Plant("tennis")
    assert p.tilt_cap is not None
    law = Balancer(BALLS["tennis"].k, pivot(p), p.tilt_cap)
    law.bound(CrankIK(p.rig), p.home, A_PLAN, V_BALANCE)
    return law


@pytest.mark.parametrize("name", ["F6", "F7", "F12", "F14"])
def test_a_path_within_its_rate_is_followed_as_it_is(name, bound_law):
    """Within the bound the way led is the path itself, bit for bit (the levels past the bound are the next test's)."""
    p = program(name, 0).path
    assert p is not None
    bound_law.set_path(p, 0.0)
    assert bound_law.way is p and bound_law.path is p
    t = np.linspace(0.0, p.duration, 241)
    assert all(np.array_equal(a, b) for a, b in zip(bound_law.way.at(t), p.at(t), strict=True))
    assert np.array_equal(bound_law.goal(5.0), p.at(5.0)[0])


@pytest.mark.parametrize("name", [f"F{n}" for n in range(1, 18)])
def test_the_way_led_keeps_the_tilt_rate_the_path_asks_within_the_bound(name, bound_law):
    """Every level of F, seed 0 (the levels turn about the centre: their rates do not depend on the seed): the jerk the way led asks, over the whole
    time — grows, changes, stops, kicks and shrink included — stays within the bound at the tilt there; where the way is an average, no point of it
    is further than the largest distance a followed path may be off the path asked."""
    p = program(name, 0).path
    assert p is not None and bound_law.limits is not None
    bound_law.set_path(p, 0.0)
    way = bound_law.way
    assert way is not None and bound_law.path is p and np.array_equal(bound_law.goal(5.0), p.at(5.0)[0])
    t = np.arange(0.0, p.duration + 0.001, 0.001)
    r, _, a = way.at(t)
    jerk = np.gradient(a, 0.001, axis=0)
    rates = np.array([bound_law.rate_at(float(x), 0.0) for x in np.hypot(a[:, 0], a[:, 1])])
    assert (np.hypot(jerk[:, 0], jerk[:, 1]) / rates).max() <= 1.0
    if way is not p:
        assert np.hypot(*(r - p.at(t)[0]).T).max() <= OFF_MM[1]
        one = way.at(5.123)
        assert all(np.allclose(o, x[0], atol=1e-9) for o, x in zip(one, way.at(np.array([5.123])), strict=True))


def test_the_judge_reads_the_path_as_asked(bound_law):
    """A ball exactly on the way led (the average) is off the path asked by just the average's distance: the judge scores the asked path, not the
    way led, and a ball on the asked path scores nothing off it."""
    p = program("F11", 0).path
    assert p is not None
    bound_law.set_path(p, 0.0)
    way = bound_law.way
    assert way is not None and way is not p
    t = np.arange(0.0, p.duration + 0.05, 0.05)
    asked = judge(program("F11", 0), [(float(x), *y) for x, y in zip(t, p.at(t)[0], strict=True)], p.duration)
    led = judge(program("F11", 0), [(float(x), *y) for x, y in zip(t, way.at(t)[0], strict=True)], p.duration)
    assert asked["path"]["rms_mm"] == 0.0
    off = np.hypot(*(way.at(t)[0] - p.at(t)[0]).T)
    assert led["path"]["rms_mm"] == pytest.approx(float(np.sqrt((off**2).mean())), abs=0.06)
