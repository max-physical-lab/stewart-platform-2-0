"""control/reference.py Path and control/balancer.py set_reference: the path's derivatives, its start, its limits, and that the feedforward
makes a ball follow a sinusoid (an ideal plate: the ball's accel is the law's own state)."""

import inspect
import math

import numpy as np
import pytest

from control.balancer import Balancer, ControlSpec
from control.reference import Infeasible, Path, check
from core.angle import DEG
from core.units import G_MM
from evals.scenarios import track

PIVOT = (0.0, 0.0, 60.0)


@pytest.mark.parametrize("shape", ["circle", "figure8"])
def test_the_path_derivatives_are_those_of_its_position(shape):
    P = Path(shape, 40.0, 2.5, 2.5)
    h = 1e-5
    for t in np.linspace(0.05, 6.0, 120):
        _, v, a, j = P.at(t)
        rp, vp, ap, _ = P.at(t + h)
        rm, vm, am, _ = P.at(t - h)
        assert np.abs((rp - rm) / (2 * h) - v).max() < 1e-4
        assert np.abs((vp - vm) / (2 * h) - a).max() < 1e-3
        assert np.abs((ap - am) / (2 * h) - j).max() < 1e-2


@pytest.mark.parametrize("shape", ["circle", "figure8"])
def test_the_path_starts_at_rest_on_the_centre_and_repeats_after_the_ramp(shape):
    P = Path(shape, 40.0, 2.0, 2.0)
    for d in P.at(0.0):
        assert not d.any()  # r, ṙ, r̈, r⃛ all zero at the start (the smoother-step's three zero-ends)
    for t in (2.5, 3.1, 4.7):
        for x, y in zip(P.at(t), P.at(t + 2.0), strict=True):
            assert np.allclose(x, y, atol=1e-9)


def test_check_refuses_a_path_the_plate_cannot_follow_and_names_the_limit():
    ok = check(Path("circle", 40.0, 2.5, 2.5), a_cap=1369.0, w_cap=12000.0)
    steady = (2 * math.pi / 2.5) ** 2 * 40.0  # ω²R, the centripetal accel of the full-size circle
    assert steady <= ok["accel"] <= 1.25 * steady  # the peak is the ramp's, a little above it
    with pytest.raises(Infeasible, match="peak accel .* > 1369 .*tilt cap"):
        check(Path("circle", 60.0, 1.0, 1.0), a_cap=1369.0, w_cap=12000.0)
    with pytest.raises(Infeasible, match="reach"):
        check(Path("circle", 105.0, 4.0, 4.0), a_cap=1e9, w_cap=1e9, reach=104.0)
    with pytest.raises(ValueError, match="shape"):
        Path("square", 40.0, 2.0, 2.0)


def _law(k: float) -> Balancer:
    """A law on a 12° cone shaped as the bound one was before 12-14 (ω 15 rad/s, r of 66°/s): the paths here are within it."""
    law = Balancer(k, PIVOT, 12.0, ControlSpec())
    law.shape(15.0, G_MM / (1 + k) * 66.0 * DEG)
    return law


def _track(path: Path, duration: float = 8.0, k: float = 0.4):
    """The law on an ideal plate: the ball's accel is the law's state a (no lag, no camera, no bias), its path from t = 0 at rest on the centre."""
    law = _law(k)
    law.set_reference(path, 0.0)
    p, v, dt, err = np.zeros(2), np.zeros(2), 1e-3, []
    for i in range(round(duration / dt)):
        t = i * dt
        law(t, {"ok": True, "pos": p.copy(), "vel": v.copy(), "bias": np.zeros(2)})
        v = v + law.a * dt
        p = p + v * dt
        if t >= path.ramp:
            err.append(np.hypot(*(p - path.at(t)[0])))
    return float(np.sqrt(np.mean(np.square(err))))


def test_the_feedforward_tracks_a_sinusoid():
    assert _track(Path("circle", 40.0, 2.5, 2.5)) < 0.5  # mm: the feedback's own error on the ideal plate


def test_a_new_target_replaces_the_path_and_is_the_fixed_target_law():
    path = Path("figure8", 40.0, 2.0, 2.0)
    a = _law(0.4)
    a.set_reference(path, 0.0)
    a.set_target((10.0, -5.0))
    b = _law(0.4)
    b.set_target((10.0, -5.0))
    assert a.ref is None
    for i in range(1, 200):
        est = {"ok": True, "pos": np.array([0.5 * i, 0.0]), "vel": np.zeros(2), "bias": np.zeros(2)}
        assert np.array_equal(a(i * 1e-3, est), b(i * 1e-3, est))


def test_a_path_told_on_the_way_to_a_target_is_followed():
    """The way is dropped: walked on, it would stand in force at its end, and the path never followed (#1921)."""
    path, law = Path("circle", 40.0, 4.0, 4.0), _law(0.4)
    p, v, dt = np.array([60.0, 0.0]), np.zeros(2), 1e-3
    law.set_target((0.0, 0.0))
    for i in range(9000):
        if i == 200:
            assert law.way is not None
            law.set_reference(path, 0.2)
        law(i * dt, {"ok": True, "pos": p.copy(), "vel": v.copy(), "bias": np.zeros(2)})
        v = v + law.a * dt
        p = p + v * dt
    assert np.hypot(*(p - path.at(8999 * dt - 0.2)[0])) < 0.5


def test_following_a_path_has_one_implementation_with_its_feedforward_and_no_switch():
    """#1341: the unfed baseline was an experiment, not a mode: set_reference, the law's state and the tracking case carry no feedforward flag."""
    assert list(inspect.signature(Balancer.set_reference).parameters) == ["self", "path", "t0"]
    law = _law(0.4)
    law.set_reference(Path("circle", 40.0, 2.5, 2.5), 0.0)
    assert not hasattr(law, "ref_ff")
    assert "ff" not in track("circle", 40.0, 2.5) and "ff" not in inspect.signature(track).parameters
