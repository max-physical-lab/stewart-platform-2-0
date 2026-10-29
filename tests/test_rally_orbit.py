"""The rally's orbit changes and the drives (docs/rally.md §4.10): the planner ranks candidates by the saturation they are
expected to cause (a strike at 96 % of the limits was taken for 4.6 mm of σ_L: 22 ms saturated, the gate is 20), and a
late replan does not move the orbit the plate is already preparing for."""

import json
from dataclasses import replace
from types import SimpleNamespace
from typing import cast

import numpy as np
import pytest

from balance.ball import BALLS
from balance.camera import Camera
from balance.wall import Wall
from catching.machine import ASSETS
from host.rallier import CONFIRM, CONNECT, LOCK_STEPS, RSPEC, Rally, RallySpec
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


def locks(me, old, new, now, **est) -> bool:
    """Rally._locks on a stand-in host: only its spec and planner are read; `est` the filter's estimate (a flight no strike
    seeded: serve; frames since: n)."""
    return Rally._locks(cast(Rally, me), old, new, now, {"serve": False, "n": 50, **est})


def _strike(tf, t_c, C=(0.0, 0.0, 200.0)):
    return SimpleNamespace(tf=tf, t_c=t_c, kind="rally", C=np.array(C, float))


def test_a_late_replan_keeps_the_orbit_in_force(planner):
    me = SimpleNamespace(spec=RallySpec(orbit_lock=0.15), planner=planner)
    step = float(planner.tfs[1] - planner.tfs[0])
    old = _strike(0.774, 10.0)
    far = _strike(0.774 - (LOCK_STEPS + 0.3) * step, 10.0)
    near = _strike(0.774 - (LOCK_STEPS - 0.3) * step, 10.0)
    assert locks(me, old, far, 9.9)  # (0.1 s before the contact: kept)
    assert not locks(me, old, near, 9.9)  # (a step or two: a refinement)
    assert not locks(me, old, far, 9.7)  # (0.3 s before: the plate has time)
    assert locks(me, old, _strike(0.774 + (LOCK_STEPS + 0.3) * step, 10.0), 9.9)  # (either way)
    assert not locks(me, old, far, 9.9, serve=True)  # (a serve, or a ball served again after strikes: its late replans are corrections)
    off = SimpleNamespace(spec=RallySpec(orbit_lock=0.0), planner=planner)
    assert not locks(off, old, far, 9.9)


def test_the_lock_waits_for_a_seed_the_frames_confirmed_and_a_contact_in_reach(planner):
    me = SimpleNamespace(spec=RallySpec(orbit_lock=0.15), planner=planner)
    step = float(planner.tfs[1] - planner.tfs[0])
    old = _strike(0.774, 10.0)
    far = _strike(0.774 - (LOCK_STEPS + 0.3) * step, 10.0)
    assert locks(me, old, far, 9.9, n=50)
    assert not locks(me, old, far, 9.9, n=RallySpec().n_min)  # (a seeded flight nobody has seen a frame of)
    assert locks(me, old, far, 9.9, n=RallySpec().n_min + CONFIRM)
    moved = _strike(far.tf, 10.0, C=(0.0, 0.0, 200.0 + 1.5 * CONNECT))  # (the ball is coming somewhere else: the plan in force misses)
    assert not locks(me, old, moved, 9.9)


def test_the_rally_gives_its_planner_the_specs_saturation_cost():
    cam = Camera(json.loads((ASSETS / "rig.json").read_text()))
    r = Rally(BALL, cam, SETUP, replace(RSPEC, sat_cost=33.0, sat_free=2.5))
    assert (r.planner.sat_cost, r.planner.sat_free) == (33.0, 2.5)
    r0 = Rally(BALL, cam, SETUP)
    assert (r0.planner.sat_cost, r0.planner.sat_free) == (SAT_COST, SAT_FREE)


def _rally(lock: float) -> dict:
    """Seed 0 of the bench's 2 px arm for 10 hits (it locks once; seed 7 did before the serve estimate changed, docs/rally.md §4.12), planned on the tick thread."""
    from rally.bench import AZ, D, H, job
    return job((0, {}, {"orbit_lock": lock}, 10, (D, H, AZ), "tick", True, True, {"px": 2.0}, 0.0, 0))[0]


def test_the_orbit_lock_in_the_closed_loop_counts_and_the_rally_goes_on():
    on, off = _rally(0.15), _rally(0.0)
    assert on["locked"] > 0 and off["locked"] == 0, (on["locked"], off["locked"])
    assert on["hits"] == off["hits"] == 10 and on["end"] == off["end"] == "cap"
    assert on["violations"] == 0
