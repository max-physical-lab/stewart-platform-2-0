"""The balancer's tilt cap at home (balance/envelope.py -> motion_space.json
home.balance): its poses are the balancer's, and the recorded cap is
certified and is where the binding direction stops. Needs the built assets
(`npm run space`) and node."""

import json
import math

import numpy as np
import pytest

from balance.ball import BALLS
from balance.control import Balancer, ControlSpec, pivot
from balance.envelope import ASSET, balance_pose, lean, reach, tilt
from balance.estimator import G_MM
from balance.plant import Plant
from twin.space import Space


def test_the_envelope_walks_the_balancers_poses():
    home, c, k = np.array([1.0, -2.0, 30.0, 0, 0, 0]), np.array([0, 0, 72.9]), 0.4
    for theta in (0.5, 7.0, 12.0):
        for push in range(0, 360, 45):
            b = Balancer(k, c, ControlSpec(tilt_max=89.0))
            n = math.sin(math.radians(theta)) * np.array([math.cos(math.radians(push)), math.sin(math.radians(push))])
            b.a = n * G_MM / (1 + k)  # the acceleration whose plate leans θ toward push
            want = home + b(0.0, {"ok": False})  # no ball, dt 0: it holds that tilt (Balance adds its base)
            p = balance_pose(home, c, theta, push)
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
    return data["home"]["pose"], data["home"]["balance"]


@pytest.mark.parametrize("name", BALLS)
def test_the_cap_is_certified_and_binds_where_recorded(name, recorded):
    home, bal = recorded
    r, c = bal["balls"][name], pivot(Plant(name))
    assert r["pivot"] == c[2], f"{name}: the pivot moved, run `npm run space`"
    s = Space()
    try:
        t, stop = reach(s, home, c, r["push"])
        assert stop is not None and math.floor(t * 100) / 100 == r["cap"], (t, stop)
        for d in range(0, 360, 60):  # the cap holds every way (sampled directions, as recorded)
            assert reach(s, home, c, (r["push"] + d) % 360, r["cap"]) == (r["cap"], None)
    finally:
        s.close()
