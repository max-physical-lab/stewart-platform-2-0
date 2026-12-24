"""control/pointplan.py: the way to a new rest point stays within the acceleration, jerk and speed it was given, starts where the ball is, ends at
rest on the target and never leaves the segment between them, whatever the ball and the plate do as it starts. control/balancer.py follows it: the score's goal stays the target, and the
command stays within its bounds whatever the estimate does with a way being planned."""

import math

import numpy as np
import pytest
from ruckig import Ruckig, RuckigError

from control.balancer import Balancer, ControlSpec
from control.pointplan import plan
from tests.test_balancer import K_BALL, PIVOT, RATE, adversarial

A_MAX, J_MAX, V_MAX = 800.0, 9000.0, 1000.0


def _walk(way, dt: float = 1e-3):
    ts = np.arange(0.0, way.duration + dt, dt)
    p, v, a = (np.array(x) for x in zip(*(way.at(t) for t in ts), strict=True))
    return ts, p, v, a


@pytest.mark.parametrize(
    ("pos", "vel", "target"),
    [
        ((0, 0), (0, 0), (60, 0)),
        ((-40, 25), (0, 0), (35, -50)),
        ((10, -5), (-120, 80), (-50, 40)),
    ],
    ids=["from rest, on an axis", "from rest, diagonal", "moving, partly toward the target"],
)
def test_the_way_keeps_its_bounds_and_ends_at_rest_on_the_target(pos, vel, target) -> None:
    way = plan(pos, vel, target, A_MAX, J_MAX, V_MAX)
    assert way is not None
    ts, p, v, a = _walk(way)
    u = np.subtract(target, pos) / math.dist(target, pos)
    assert np.allclose(p[0], pos) and np.allclose(v[0], (u @ vel) * u) and np.allclose(a[0], 0)
    assert (
        np.allclose(p[-1], target, atol=1e-6) and np.allclose(v[-1], 0, atol=1e-6) and np.allclose(a[-1], 0, atol=1e-6)
    )
    assert np.linalg.norm(a, axis=1).max() <= A_MAX * (1 + 1e-6)
    assert np.linalg.norm(a, axis=1).max() > 0.8 * A_MAX  # (it does use the bound: a test that can fail)
    assert np.linalg.norm(np.diff(a, axis=0), axis=1).max() / 1e-3 <= J_MAX * (1 + 1e-3)


def _planned(pos, vel, a, bias, target):
    """The way the bench's law plans when it is told `target` with the ball at `pos` and `vel` and the plate giving `a` (mm, mm/s, mm/s²)."""
    law = Balancer(0.55, PIVOT, 19.511, ControlSpec())
    law.shape(18.47, 5078.0)
    law.set_target(target)
    law.a = np.asarray(a, float)
    law(
        0.0, {"ok": True, "pos": np.asarray(pos, float), "vel": np.asarray(vel, float), "bias": np.asarray(bias, float)}
    )
    assert law.way is not None
    return law.way


def _on_its_segment(way, pos, target) -> None:
    p = np.array([way.at(t)[0] for t in np.linspace(0, way.duration, 300)])
    n = math.dist(pos, target)
    u = np.subtract(target, pos) / n
    along, off = (p - pos) @ u, (p - pos) @ (-u[1], u[0])
    assert np.abs(off).max() < 1e-6 and along.min() > -1e-6 and along.max() < n + 1e-6, (pos, target)
    assert np.hypot(*p.T).max() < max(math.hypot(*pos), math.hypot(*target)) + 1e-6  # (so: on the plate)
    assert way.duration <= _planned(pos, (0, 0), (0, 0), (0, 0), target).duration + 1e-6


@pytest.mark.parametrize(
    ("pos", "vel", "a", "bias", "target"),
    [
        ((-73.4, -3.5), (-4.1, 8.5), (655, -416), (-127, 118), (0, 0)),
        ((2.9, 3.8), (-21.3, -17.1), (-152, 60), (-59, -92), (7, -79.7)),
        ((-112.8, -11.3), (-187.2, -19.2), (-865, 232), (-125, 233), (0, 0)),
        ((-11.9, 67.9), (364.7, -138.3), (312, 2079), (72, -46), (0, 0)),
        ((60, 0), (0, 0), (-1000, 0), (0, 0), (0, 0)),
    ],
    ids=["n at 27.89 s", "r at 15.23 s", "r at 16.44 s", "r at 22.15 s", "at rest, the plate 9° toward the target"],
)
def test_where_a_way_once_left_the_plate_it_stays_on_its_segment(pos, vel, a, bias, target) -> None:
    """The states of the REAL trials n and r (12-24) as the target changed: the ways planned there went 0.9 to 2.7 m out; and a start along the line
    whose way went 129 mm past the target (#1911)."""
    _on_its_segment(_planned(pos, vel, a, bias, target), pos, target)


def test_whatever_the_ball_and_the_plate_do_the_way_never_leaves_its_segment() -> None:
    """Every state a target can meet: the ball anywhere on the plate at any speed to plan_v and past it, the plate at any tilt to its cap, the
    filter's bias as large, the target anywhere in reach."""
    cap = Balancer(0.55, PIVOT, 19.511).a_cap
    rng = np.random.default_rng(0)

    def disk(most: float) -> np.ndarray:
        angle, r = rng.uniform(0, 2 * math.pi), most * rng.choice([0.0, 1.0, rng.uniform()])
        return r * np.array([math.cos(angle), math.sin(angle)])

    for _ in range(1500):
        pos, target = disk(140.0), disk(105.0)
        if math.dist(pos, target) > 1e-6:
            _on_its_segment(_planned(pos, disk(1.2 * ControlSpec.plan_v), disk(cap), disk(cap), target), pos, target)


def test_the_balancer_walks_the_way_and_the_score_still_reads_the_target() -> None:
    law = Balancer(K_BALL, PIVOT, 12.0, ControlSpec(plan=0.5))
    law.shape(15.0, RATE)
    est = {"ok": True, "pos": np.zeros(2), "vel": np.zeros(2), "bias": np.zeros(2)}
    law.set_target((60.0, 0.0))
    law(0.0, est)
    law(0.001, est)
    assert law.way is not None and law.way.duration > 0.1
    assert np.allclose(
        law.goal(0.001), (60.0, 0.0)
    )  # (the trial's score judges the ball against the target, not the way)
    peak = max(float(np.linalg.norm(law.way.at(t)[2])) for t in np.linspace(0, law.way.duration, 200))
    assert peak <= 0.5 * law.a_cap * (1 + 1e-6)
    law(0.002 + law.way.duration, est)
    assert law.way is None  # walked: the fixed-target law (and its rest zone) again
    law(0.01 + law.way_t0 + 1.0, {"ok": False})
    assert law.way_due  # a ball lost is planned for anew where it is found


@pytest.mark.parametrize("cone", [3.0, 23.2])
def test_with_a_way_planned_the_command_stays_within_its_bounds(cone: float, monkeypatch) -> None:
    monkeypatch.setattr(
        "tests.test_balancer.Balancer", lambda k, c, cone: Balancer(k, c, cone, ControlSpec(plan=1.0, plan_jerk=1.0))
    )
    law, ts, a = adversarial(cone, 0)
    dt = np.diff(ts)
    v = np.diff(a, axis=0) / dt[:, None]
    assert law.spec.plan == 1.0
    assert np.linalg.norm(a, axis=1).max() <= law.a_cap * (1 + 1e-12)
    assert np.linalg.norm(v, axis=1).max() <= law.w_cap * (1 + 1e-9)


@pytest.mark.parametrize("error", [RuckigError, ValueError])
def test_no_way_found_is_a_step_not_an_exception(error: type[Exception], monkeypatch) -> None:
    assert plan((30, 40), (5, 0), (30, 40), A_MAX, J_MAX, V_MAX) is None  # (there already)

    class Finds(Ruckig):
        def calculate(self, *_):
            raise error("no way")

    monkeypatch.setattr("control.pointplan.Ruckig", Finds)
    law = Balancer(K_BALL, PIVOT, 12.0)
    law.shape(15.0, RATE)
    law.set_target((60.0, 0.0))
    for t in (0.0, 0.01, 0.02):
        law(t, {"ok": True, "pos": np.zeros(2), "vel": np.zeros(2), "bias": np.zeros(2)})
    assert law.way is None and law.a[0] > 0  # (toward the target all the same)
