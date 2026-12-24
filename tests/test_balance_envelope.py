"""The balancer's tilt cap at home (control/envelope.py -> motion_space JSON
home.balance): its poses are the balancer's, the sampled cap is where the
binding direction stops, and the cap consumers read is the cone certified below it. Needs the built assets
(`npm run space`)."""

import json
import math

import numpy as np
import pytest

from hw.ball import BALLS
from control.balancer import Balancer, ControlSpec
from plant.ballbody import pivot
from control.envelope import ASSET, lean, reach
from kin.tilt import tilt_pose, toward as tilt
from core.angle import floor2
from core.units import G_MM
from plant.plant import Plant
from space.runtime import Space
from tests.estimates import no_ball


def test_the_envelope_walks_the_balancers_poses():
    home, c, k = np.array([1.0, -2.0, 30.0, 0, 0, 0]), np.array([0, 0, 72.9]), 0.4
    for theta in (0.5, 7.0, 12.0):
        for push in range(0, 360, 45):
            b = Balancer(k, c, 89.0, ControlSpec())
            b.shape(15.0, 1e9)  # (dt 0: no step is taken, any shaper holds)
            n = math.sin(math.radians(theta)) * np.array([math.cos(math.radians(push)), math.sin(math.radians(push))])
            b.a = n * G_MM / (1 + k)  # the acceleration whose plate leans θ toward push
            want = home + b(0.0, no_ball())  # no ball, dt 0: it holds that tilt (Balance adds its base)
            p = tilt_pose(home, c, theta, push)
            assert p == pytest.approx(want, abs=1e-9), (theta, push)
            assert tilt(theta, push) == pytest.approx(tuple(want[3:5]), abs=1e-9)
            assert lean(p) == pytest.approx(theta, abs=1e-9)


@pytest.fixture(scope="module")
def recorded():
    data = json.loads(ASSET.read_text())
    s = Space()
    try:
        assert s.signature == data["signature"], "motion_space.json is stale: run `npm run space`"
    finally:
        s.close()
    assert "balance" in data["home"], "motion_space.json has no home.balance: run `npm run space`"
    assert data["home"]["balance"].get("wall") == "fast", (
        "home.balance was certified on the meshes, not the fast wall: run `uv run python -m control.envelope`"
    )
    return data["home"]["pose"], data["home"]["balance"]


@pytest.mark.parametrize("name", BALLS)
def test_the_cap_is_certified_and_binds_where_recorded(name, recorded):
    home, bal = recorded
    r, c = bal["balls"][name], pivot(Plant(name))
    assert r["pivot"] == c[2], f"{name}: the pivot moved, run `npm run space`"
    s = Space()
    try:
        t, stop = reach(s, home, c, r["push"], r["walk"]["to"])  # the binding walk, again
        # the walk's stop is a root found by bisection through libm and BLAS: the recording platform's last digits
        # (1e-14 apart on linux) are not part of the claim, which is where the walk stops (rtol 1e-12) and the cap under it
        assert stop is not None and t == pytest.approx(r["walk"]["at"], rel=1e-12) and floor2(t) == r["sampled"], (
            t,
            stop,
        )
        for push in sorted({r["push"], *range(0, 360, 60)}):  # walked to the sampled cap when recorded
            assert reach(s, home, c, push, r["sampled"]) == (r["sampled"], None), push
    finally:
        s.close()
    # what consumers run: the cone below the sampled cap, certified as a region (control/cone.py; 41–74 s a ball, not rerun here)
    assert r["cap"] == r["cone"]["cap_certified"] <= r["sampled"], r
    assert Plant(name).tilt_cap == r["cap"]


def test_a_walk_does_not_depend_on_the_walk_before(recorded):
    """No forget anywhere: a verdict is its own (space/probe.py). The JS's was not:
    golf toward 211° reached 11.94° fresh, 12.17° right after a walk toward 212°."""
    home, _ = recorded
    c, s = pivot(Plant("golf")), Space()
    try:
        after = {before: (reach(s, home, c, before), reach(s, home, c, 211.0))[1] for before in (212.0, 215.0)}
    finally:
        s.close()
    assert after[212.0] == after[215.0], after
