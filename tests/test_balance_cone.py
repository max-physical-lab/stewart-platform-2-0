"""The balancer's tilt cone certified as a region (control/cone.py): its cover's rate bound holds on the
family itself, and a cone it certifies with each pose's own error ball holds up to the oracle (space/oracle.py:
the real ball sampled, the full exact check) at poses between its corners."""

import math

import numpy as np

from control import cone
from kin.tilt import tilt_pose
from space.error import ERR
from space.oracle import Oracle
from space.space import FAST
from space.runtime import server
from tests.built import home as built_home

C = np.array([0.0, 0.0, 76.0])  # mm: about golf's pivot


def _m(d, rho):
    return float(np.linalg.norm(d[:3]) + rho * math.radians(np.abs(d[3:]).sum()))


def test_the_rate_bound_holds_on_the_family():
    """m(x(θ, φ) − x(θ', φ')) ≤ (|c| + ρ)·(La·|Δθ| + Lb·|Δφ|) with La, Lb at the larger θ, on random pairs up
    to 40°, cell-sized steps, and across φ's wrap."""
    rng, rho, home, worst = np.random.default_rng(3), ERR["rho"], np.zeros(6), 0.0
    for _ in range(20_000):
        big = rng.random() < 0.5  # half the pairs cell-sized (the first grid: cap/4 × π/4)
        t1 = rng.uniform(0, math.radians(40))
        t0 = t1 - rng.uniform(0, math.radians(4 if big else 1)) * rng.random()
        p0 = rng.uniform(0, 2 * math.pi)
        p1 = p0 + rng.uniform(-1, 1) * (math.pi / 4 if big else 0.05)
        a, b = (tilt_pose(home, C, math.degrees(t), math.degrees(p)) for t, p in ((max(t0, 0), p0), (t1, p1)))
        la, lb = cone._rate(C, rho, t1)
        bound = la * abs(t1 - max(t0, 0)) + lb * abs(p1 - p0)
        if bound > 0:
            worst = max(worst, _m(b - a, rho) / bound)
    assert worst <= 1.0, worst


def test_a_cone_certified_with_its_own_balls_holds_to_the_oracle():
    sp, home = server().space, np.asarray(built_home(), float)
    r = cone.certify_cone(sp, home, C, 3.0, own=True)
    assert r["ok"] and r["cap_certified"] == 3.0, r
    oracle, rng, P = Oracle(), np.random.default_rng(8), sp.platform()
    assert sp.check(P, home, FAST)["stop"] is None
    s0 = P.save()
    for _ in range(6):
        th, ph = rng.uniform(0, 3.0), rng.uniform(0, 360)
        P.restore(s0)
        assert P.solve(tilt_pose(home, C, th, ph)).ok
        bad, _, _ = oracle.at(P, n=6)
        assert bad is None, (th, ph, bad)


class _Wall:
    """Corners whose cells can never close: every pose passes at the least ball and none at a larger one (the cap at a wall)."""

    c, checks = C, 0

    def __init__(self):
        self.got: dict = {}

    def passes(self, th, ph, k):
        self.checks += 1
        return k <= 0


def test_a_cap_at_a_wall_ends_within_the_budget_and_is_not_certified(monkeypatch):
    """A grid pass that cannot close its cells (splitting them down to DEPTH: hours at e = −3) runs out of BUDGET: that cap is unknown,
    so not certified, and the search ends with the cap it did certify (here none) instead of running on."""
    monkeypatch.setattr(cone, "BUDGET", 300)
    corners = _Wall()
    r = cone.certify_sector(corners, ERR, 20.0)
    assert r["ok"] is False and r["cap_certified"] < 20.0
    assert corners.checks < 300 * 40  # (each of the ~11 bisection passes spends at most BUDGET + one cell's corners)
