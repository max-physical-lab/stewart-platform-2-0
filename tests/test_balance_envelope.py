"""The balancer's tilt cap at home (balance/envelope.py -> motion_space.json
home.balance): its poses are the balancer's, and the recorded cap is
certified and is where the binding direction stops. Needs the built assets
(`npm run space`) and node."""

import json
import math

import numpy as np
import pytest

from balance.ball import BALLS
from balance.control import pivot, tilt_for
from balance.envelope import ASSET, balance_pose, lean, reach, tilt
from balance.estimator import G_MM
from balance.kin import pose_rotation
from balance.plant import Plant
from twin.space import Space


def test_the_envelope_walks_the_balancers_poses():
    home, c, k = np.array([1.0, -2.0, 30.0, 0, 0, 0]), np.array([0, 0, 72.9]), 0.4
    for theta in (0.5, 7.0, 12.0):
        for phi in range(0, 360, 45):
            n = math.sin(math.radians(theta)) * np.array([math.cos(math.radians(phi)), math.sin(math.radians(phi))])
            roll, pitch = tilt_for(n * G_MM / (1 + k), k, 90.0)  # the acceleration that leans the normal so
            assert tilt(theta, phi) == pytest.approx((roll, pitch), abs=1e-9)
            p = balance_pose(home, c, theta, phi)
            assert p == pytest.approx(home + [*(c - pose_rotation(roll, pitch, 0) @ c), roll, pitch, 0], abs=1e-9)
            assert lean(p) == pytest.approx(theta, abs=1e-9)


@pytest.fixture(scope="module")
def recorded():
    home = json.loads(ASSET.read_text())["home"]
    assert "balance" in home, "motion_space.json has no home.balance: run `npm run space`"
    return home["pose"], home["balance"]


@pytest.mark.parametrize("name", BALLS)
def test_the_cap_is_certified_and_binds_where_recorded(name, recorded):
    home, bal = recorded
    r, c = bal["balls"][name], pivot(Plant(name))
    assert r["pivot"] == pytest.approx(c[2], abs=1e-6), f"{name}: the pivot moved, run `npm run space`"
    s = Space()
    try:
        t, stop = reach(s, home, c, r["phi"])
        assert stop is not None and math.floor(t * 100) / 100 == r["cap"], (t, stop)
        for phi in range(0, 360, 60):  # the cap holds every way (sampled directions, as recorded)
            assert reach(s, home, c, (r["phi"] + phi) % 360, r["cap"]) == (r["cap"], None)
    finally:
        s.close()
