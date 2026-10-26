"""The rally's orbit changes and the drives (docs/rally.md §4.10): the planner ranks candidates by the saturation they are
expected to cause (a strike at 96 % of the limits was taken for 4.6 mm of σ_L: 22 ms saturated, the gate is 20), and a
late replan does not move the orbit the plate is already preparing for."""

import json
from types import SimpleNamespace
from typing import cast

import numpy as np
import pytest

from balance.ball import BALLS
from balance.camera import Camera
from balance.wall import Wall
from catching.machine import ASSETS
from host.rallier import LOCK_STEPS, Rally, RallySpec
from rally.orbit import Setup
from rally.plan import SAT_COST, SAT_FREE, Dribble, RallyPlanner
from returning.plan import LIMITS, Planner
from returning.strike import law

BALL = BALLS["tennis"]
SETUP = Setup(Wall(distance=0.3, azimuth=270.0), 0.8)
RATE = LIMITS.index("rate")


@pytest.fixture(scope="module")
def planner():
    cam = Camera(json.loads((ASSETS / "rig.json").read_text()))
    return RallyPlanner(BALL, law(BALL), SETUP, cam.center, cam.plate_top, 140.0)


def _R(rate, shape=(1, 1, 1)):
    R = np.zeros((*shape, len(LIMITS)))
    R[..., RATE] = rate
    return R


def test_expected_saturation_grows_with_the_strike_speed_and_the_rate_usage(planner):
    u = np.array([400.0, 600.0, 800.0, 900.0])
    s = planner.sat_ms(u, 0.8)
    assert np.all(np.diff(s) > 0) and s[0] < 1.0 and 4.0 < s[-1] < 20.0
    assert np.all(np.diff(planner.sat_ms(700.0, np.array([0.5, 0.7, 0.9, 1.0]))) > 0)
    assert np.isfinite(planner.sat_ms(700.0, np.inf))  # (an infeasible candidate's rate: capped, not nan)


def test_the_ranking_charges_only_the_hard_strikes(planner):
    cheap = planner._risk(np.full((1, 1, 1), 600.0), _R(0.75))
    hard = planner._risk(np.full((1, 1, 1), 835.0), _R(0.945))
    assert cheap.item() == 0.0 and planner.sat_ms(600.0, 0.75) < SAT_FREE
    # seed 2008, hit 10: the nominal orbit (835 mm/s, 0.945) against the next one down (745 mm/s, 0.84) was 4.6 mm
    # of σ_L apart; the saturation it is expected to cause must now outweigh that
    step = (planner._risk(np.full((1, 1, 1), 835.0), _R(0.945)) - planner._risk(np.full((1, 1, 1), 745.0), _R(0.84))).item()
    assert hard.item() > 5.0 and step > 4.6
    planner.sat_cost = 0.0
    try:
        assert planner._risk(np.full((1, 1, 1), 835.0), _R(0.945)).item() == 0.0
    finally:
        planner.sat_cost = SAT_COST


def test_return_and_the_dribble_are_not_charged(planner):
    cam = Camera(json.loads((ASSETS / "rig.json").read_text()))
    d = Dribble(BALL, law(BALL), SETUP, cam.center, cam.plate_top, 140.0)
    assert d._risk(np.full((1, 1, 1), 900.0), _R(0.99)) == 0.0
    assert Planner._risk(planner, np.full((1, 1, 1), 900.0), _R(0.99)) == 0.0  # (adds exactly nothing to Return's score)


def locks(me, old, new, now) -> bool:
    """Rally._locks on a stand-in host: only its spec, planner and strike count are read."""
    return Rally._locks(cast(Rally, me), old, new, now)


def _strike(tf, t_c):
    return SimpleNamespace(tf=tf, t_c=t_c, kind="rally")


def test_a_late_replan_keeps_the_orbit_in_force(planner):
    me = SimpleNamespace(spec=RallySpec(orbit_lock=0.15), planner=planner, struck=1)
    step = float(planner.tfs[1] - planner.tfs[0])
    old = _strike(0.774, 10.0)
    far = _strike(0.774 - (LOCK_STEPS + 0.3) * step, 10.0)
    near = _strike(0.774 - (LOCK_STEPS - 0.3) * step, 10.0)
    assert locks(me, old, far, 9.9)  # (0.1 s before the contact: kept)
    assert not locks(me, old, near, 9.9)  # (a step or two: a refinement)
    assert not locks(me, old, far, 9.7)  # (0.3 s before: the plate has time)
    assert locks(me, old, _strike(0.774 + (LOCK_STEPS + 0.3) * step, 10.0), 9.9)  # (either way)
    serve = SimpleNamespace(spec=RallySpec(orbit_lock=0.15), planner=planner, struck=0)
    assert not locks(serve, old, far, 9.9)  # (the serve's strike: its late replans are its corrections)
    off = SimpleNamespace(spec=RallySpec(orbit_lock=0.0), planner=planner, struck=1)
    assert not locks(off, old, far, 9.9)
