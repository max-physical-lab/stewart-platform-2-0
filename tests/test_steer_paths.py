"""catching/steer.py's own paths: the low hop's U-null (its sign against impact.mirror's touch), EARLY's target (gated on
σ_vz and on a dock planned next, not on n_min), CARRY (U nulled at the next contact, the lift at where the ball lands there), a new
plan's dock leveling the tilt aimed at a contact it no longer has, the relative-scaling fallback, and the carry's guard
against a next contact within the hold (a quintic over 0 s raised through the worker into the host)."""

import math
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from balance.ball import BALLS
from catching.impact import mirror
from catching.steer import HOLD, RAMP, TILT_MAX, SteerCatch
from catching.traj import Path

GOLF = BALLS["golf"]
E, K = GOLF.restitution, GOLF.k
REST = Path(25.0, 0.0).cruise(2.0)  # the plate at rest at z 25


def _steer(ok=lambda tilt: True, **kw) -> Any:
    c: Any = SteerCatch.__new__(SteerCatch)
    c.theta, c.tilt, c.last, c.learn, c.U, c.aim, c.stats, c.u_after = np.zeros(2), None, None, None, None, None, {}, []
    c.flight = SimpleNamespace(resets=0, bounces=0)
    c.spec = SimpleNamespace(n_min=3, sigma_vz=80.0, plan_delay=0.01, lag=0.0)
    c.ball = GOLF
    c.slid = c.xs = c.ys = None
    c.base, c.home_xy = np.array([0.0, 0.0, 25.0]), np.zeros(2)
    c.pending, c.events, c.path = None, [], REST
    c._rates_ok = lambda tilt, t0, t1, heave, cap=None: ok(tilt)
    c._next_contact = lambda *a: None
    for k_, v in kw.items():
        setattr(c, k_, v)
    return c


def _est(vel, n=5, sigma=50.0, bounces=0, t=0.0):
    return {"ok": True, "landed": False, "bounces": bounces, "n": n, "sigma_vz": sigma, "t": t,
            "pos": np.array([0.0, 0.0, 300.0]), "vel": np.array([*vel, -1000.0])}


def _n(c, s):
    return np.array([c.tilt[0].at(s), c.tilt[1].at(s)])


def test_a_low_hop_nulls_u_and_the_sign_is_the_touch_laws():
    """v_rel 1000 at rest: a 0.16 s hop (under T_HOME): the tilt nulls U = v/(1+k) (no spin, first flight); the plate
    leaning that way, impact.mirror's touch leaves the ball rolling at 0, whatever friction does."""
    c = _steer()
    c.U = (0, 0, np.array([100.0, 0.0]) / (1 + K))
    c._steer_at(_est([100.0, 0.0]), REST, 0.0, 0.1, 0.0, 1000.0, 25.0)
    m = _n(c, 0.1)
    assert m[0] < 0 and m[1] == pytest.approx(0.0) and abs(m[0]) < TILT_MAX
    assert c.last[4] == pytest.approx(np.zeros(2), abs=1e-9)  # U_out
    for mu in (0.005, 0.4):  # slid through, stuck
        ox, _, wr, _, _ = mirror(0.1, 1.0, math.asin(-m[0]), 0.0, E, mu, K)
        assert (float(ox) + K * float(wr)) / (1 + K) == pytest.approx(0.0, abs=5e-3 * 0.1)  # m/s (small-angle: ~θ²; the wrong sign: −0.14)
    assert c.stats["steer_fit"] == {"full": 1}


def test_u_unknown_levels_the_plate_and_does_not_carry():
    c = _steer()
    c._next_contact = lambda *a: pytest.fail("no carry without U")
    c._steer_at(_est([100.0, 0.0], bounces=1), REST, 0.0, 0.1, 0.0, 1000.0, 25.0)
    assert _n(c, 0.1) == pytest.approx(np.zeros(2)) and c.last[4] is None and c.stats["steer_u_unknown"] == 1


def test_carry_nulls_u_at_the_next_contact_its_lift_where_the_ball_lands():
    c = _steer()
    c.U = (0, 0, np.array([100.0, 0.0]) / (1 + K))
    c.theta = np.array([0.002, -0.001])
    t2, v2 = 0.25, 700.0
    c._next_contact = lambda *a: (t2, v2)
    c._steer_at(_est([100.0, 0.0]), REST, 0.0, 0.1, 0.0, 1500.0, 25.0)  # a 0.24 s bounce: aimed home, U left nonzero
    m, U_out = _n(c, 0.1), c.last[4]
    assert U_out == pytest.approx(np.array([100.0, 0.0]) / (1 + K) + (1 + E) * 1500.0 * (m + c.theta) / (1 + K))
    assert np.linalg.norm(U_out) > 10.0
    n2 = -(1 + K) * U_out / ((1 + E) * v2) - c.theta
    assert _n(c, t2) == pytest.approx(n2) and _n(c, t2 + HOLD) == pytest.approx(n2)
    c2 = np.array([100.0, 0.0]) * 0.1 + (np.array([100.0, 0.0]) + (1 + E) * 1500.0 * (m + c.theta)) * (t2 - 0.1)
    assert c.tilt[2].at(t2) == pytest.approx(float(n2 @ c2))  # (the slide at rest at 0: the plate under home)
    assert max(p.t for p in c.tilt) == pytest.approx(t2 + HOLD + RAMP) and c.aim == (0.1, t2, False)
    assert c.stats["steer_carries"] == 1 and c.stats["steer_fit"] == {"carry": 1}


def test_the_carry_needs_a_segment_between_the_holds():
    """A plate rising into a slow ball meets it within the hold: no carry (it was a quintic over 0 s)."""
    c = _steer()
    rising = Path(25.0, 0.1).to(0.2, (60.0, 600.0, 0.0))
    del c._next_contact
    assert c._next_contact(rising, 0.1, 25.0, 50.0) is None
    assert c._next_contact(REST, 0.1, 25.0, 600.0) is not None  # a 0.12 s hop at rest: carried


def test_the_fallback_scales_the_change_from_the_tilt_in_force():
    now = np.array([0.03, 0.0])
    c = _steer(ok=lambda tilt: abs(tilt[0].at(0.1)) < 0.04)  # (the full aim, −0.0556, fails)
    c.U = (0, 0, np.array([100.0, 0.0]) / (1 + K))
    c.tilt = (Path(now[0], -1.0).cruise(0.0), Path(0.0, -1.0).cruise(0.0), Path(0.0, -1.0).cruise(0.0))
    c._steer_at(_est([100.0, 0.0]), REST, 0.0, 0.1, 0.0, 1000.0, 25.0)
    n = -(1 + K) * c.U[2] / ((1 + E) * 1000.0)  # the aim: −0.0556
    assert _n(c, 0.1) == pytest.approx(now + 0.5 * (n - now)) and c.stats["steer_fit"] == {"half": 1}


def test_none_fitting_levels_the_tilt_in_force():
    c = _steer(ok=lambda tilt: max(p.t for p in tilt) < 0.1)  # the aims (to 0.19 s) fail, the ease (0.08 s) passes
    c.U = (0, 0, np.array([100.0, 0.0]) / (1 + K))
    c.tilt = (Path(0.03, -1.0).cruise(0.0).to(0.5, (0.0, 0, 0)), Path(0.0, -1.0).cruise(0.5), Path(0.0, -1.0).cruise(0.5))
    c._steer_at(_est([100.0, 0.0]), REST, 0.0, 0.1, 0.0, 1000.0, 25.0)
    assert c.stats["steer_fit"] == {"none": 1} and max(p.t for p in c.tilt) == pytest.approx(RAMP) and c.aim is None


def test_early_targets_the_contact_the_heave_in_force_meets_once_well_seen():
    from catching.plan import flight

    t, zb, _ = flight(300.0, -1000.0, GOLF, 0.0)
    c = _steer()
    got = c._target(_est([0.0, 0.0], sigma=300.0), 0.0, False, t, zb)
    assert got is not None and got[0] is REST and got[3] is True and got[2] > 0.1
    assert c._target(_est([0.0, 0.0], n=1, sigma=300.0), 0.0, False, t, zb) is not None  # n_min not a gate (doc)
    assert c._target(_est([0.0, 0.0], sigma=500.0), 0.0, False, t, zb) is None  # σ_vz past EARLY_SIGMA
    c.events = [{"kind": "dock", "t": got[2]}]  # the plan in force docks it: nothing to push with
    assert c._target(_est([0.0, 0.0]), 0.0, False, t, zb) is None


def test_a_new_plans_dock_levels_an_early_tilt_aimed_at_it():
    c = _steer()
    c.U = (0, 0, np.array([100.0, 0.0]) / (1 + K))
    c._steer_at(_est([100.0, 0.0]), REST, 0.0, 0.15, 0.0, 1000.0, 25.0, early=True)
    assert c.aim == (0.15, 0.15, True) and abs(_n(c, 0.15)[0]) > 0
    c.pending = (0.04, REST, [{"kind": "dock", "t": 0.16}])  # the flight's first plan: a dock
    assert c._target(_est([100.0, 0.0]), 0.03, True, np.zeros(1), np.zeros(1)) is None
    assert c.aim is None and max(p.t for p in c.tilt) == pytest.approx(0.04 + RAMP)
    assert _n(c, 0.15) == pytest.approx(np.zeros(2))
    assert c.stats["steer_dock_levels"] == c.stats["steer_early_leveled_for_dock"] == c.stats["steer_early_aims"] == 1
