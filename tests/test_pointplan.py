"""control/pointplan.py: the way to a new rest point stays within the acceleration, jerk and speed it was given, starts where the ball is and
ends at rest on the target; from rest it is a straight line. control/balancer.py follows it: the score's goal stays the target, and the
command stays within its bounds whatever the estimate does with a way being planned."""

import math

import numpy as np
import pytest

from control.balancer import Balancer, ControlSpec
from control.pointplan import plan
from tests.test_balancer import K_BALL, PIVOT, RATE, adversarial

A_MAX, J_MAX, V_MAX = 800.0, 9000.0, 1000.0


def _walk(way, dt: float = 1e-3):
    ts = np.arange(0.0, way.duration + dt, dt)
    p, v, a = (np.array(x) for x in zip(*(way.at(t) for t in ts), strict=True))
    return ts, p, v, a


@pytest.mark.parametrize(
    ("pos", "vel", "acc", "target"),
    [
        ((0, 0), (0, 0), (0, 0), (60, 0)),
        ((-40, 25), (0, 0), (0, 0), (35, -50)),
        ((10, -5), (120, 80), (300, -200), (-50, 40)),
    ],
    ids=["from rest, on an axis", "from rest, diagonal", "moving and accelerating"],
)
def test_the_way_keeps_its_bounds_and_ends_at_rest_on_the_target(pos, vel, acc, target) -> None:
    way = plan(pos, vel, acc, target, A_MAX, J_MAX, V_MAX)
    assert way is not None
    ts, p, v, a = _walk(way)
    assert np.allclose(p[0], pos) and np.allclose(v[0], vel) and np.allclose(a[0], acc, atol=1e-6)
    assert (
        np.allclose(p[-1], target, atol=1e-6) and np.allclose(v[-1], 0, atol=1e-6) and np.allclose(a[-1], 0, atol=1e-6)
    )
    start_a = max(A_MAX, float(np.linalg.norm(acc)))  # (a start outside the bound is brought within it, not jumped)
    assert np.linalg.norm(a, axis=1).max() <= start_a * (1 + 1e-6) + 1e-6
    jerk = np.linalg.norm(np.diff(a, axis=0), axis=1) / np.diff(ts)
    assert jerk.max() <= J_MAX * math.sqrt(2) * (
        1 + 1e-3
    )  # (per axis within its share; the vector within √2 of it at worst)


def test_from_rest_the_way_is_a_straight_line_within_the_vector_bounds() -> None:
    way = plan((-40, 25), (0, 0), (0, 0), (35, -50), A_MAX, J_MAX, V_MAX)
    assert way is not None
    ts, p, v, a = _walk(way)
    d = np.array([75.0, -75.0]) / math.hypot(75, 75)
    off = (p - p[0]) - np.outer((p - p[0]) @ d, d)
    assert np.abs(off).max() < 1e-6
    assert np.linalg.norm(a, axis=1).max() <= A_MAX * (1 + 1e-6)
    assert np.linalg.norm(a, axis=1).max() > 0.9 * A_MAX  # (it does use the bound: a test that can fail)
    assert np.linalg.norm(np.diff(a, axis=0), axis=1).max() / 1e-3 <= J_MAX * (1 + 1e-3)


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


@pytest.mark.parametrize(
    "why",
    ["limits far too small for the state (RuckigError)", "a duration past Ruckig's bound (code -101, ValueError)"],
)
def test_no_way_found_is_none_not_an_exception(why: str) -> None:
    if why.startswith("limits"):
        assert plan((0, 0), (800, -800), (600, 600), (70, 70), 1e-3, 1e-3, V_MAX) is None
    else:  # the adversarial walk of tests/test_balancer.py met it at cone 23.2 (the default plan); the law then steps, as without a plan
        law, _, _ = adversarial(23.2, 0)
        assert law.spec.plan > 0
