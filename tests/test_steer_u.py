"""catching/steer.py's U bookkeeping across the touches it aims (catching/steerlearn.py u_after): a carried second touch
updates U (it read the first touch's U_out, 50–100 mm/s stale, before b9d2bce9's review); a tilt leveled after its
first touch keeps that touch's θ reading and U, and leaves U unknown after a carried touch the ease runs through; a dock
after both touches changes nothing; a new plan without events levels the tilt (as a dock); EARLY skipped for a dock is
counted apart from an early tilt leveled for one; the low hop's U-null for pingpong (k 2/3) against impact.mirror."""

import math

import numpy as np
import pytest

from balance.ball import BALLS
from catching.impact import mirror
from catching.steer import HOLD, RAMP
from catching.traj import Path
from tests.test_steer_paths import GOLF, REST, _est, _n, _steer

E, K = GOLF.restitution, GOLF.k
T2, V2 = 0.25, 700.0


def _carried():
    c = _steer()
    c.U = (0, 0, np.array([100.0, 0.0]) / (1 + K))
    c.theta = np.array([0.002, -0.001])
    c._next_contact = lambda *a: (T2, V2)
    c._steer_at(_est([100.0, 0.0]), REST, 0.0, 0.1, 0.0, 1500.0, 25.0)  # a 0.24 s bounce: aimed home, carried to T2
    assert c.aim == (0.1, T2, False)
    return c


def test_u_after_a_carried_touch_is_the_carrys():
    c = _carried()
    U_out, n2 = c.last[4], _n(c, T2)
    U2 = U_out + (1 + E) * V2 * (n2 + c.theta) / (1 + K)  # n2 nulls U_out: ~0
    assert np.linalg.norm(U_out) > 10.0 and U2 == pytest.approx(np.zeros(2), abs=1e-9)
    c.flight.bounces = 1
    c._learn({**_est([0.0, 0.0], bounces=1), "n": 1})  # the flight after the first touch
    assert c._u_in((0, 1)) == pytest.approx(U_out)
    c.flight.bounces = 2
    c._learn({**_est([0.0, 0.0], bounces=2), "n": 1})  # after the carried one: its U, not the first's
    assert c._u_in((0, 2)) == pytest.approx(U2, abs=1e-9) and not c.u_after


def test_a_dock_between_the_touches_keeps_the_first_and_voids_the_carry_it_eases_through():
    c = _carried()
    last, first = c.last, c.u_after[0]
    c._docked(0.15, REST)  # aim[0] ≤ cut < aim[1]: leveled from 0.15 (past the first hold), flat by 0.15 + RAMP
    assert c.last is last and c.u_after[0] is first and c.aim is None  # the first touch met its tilt: θ reads it
    assert 0.15 + RAMP < T2 and len(c.u_after) == 1  # flat before T2: an unaimed touch keeps U (no entry)
    d = _carried()
    d._docked(0.2, REST)  # the ease (to 0.28) runs through T2: U unknown after it
    assert d.u_after[1][1] == (0, 2) and d.u_after[1][2] is None and d.last is not None
    assert _n(d, T2 + HOLD + RAMP) == pytest.approx(np.zeros(2))


def test_a_dock_after_both_touches_changes_nothing():
    c = _carried()
    tilt, after = c.tilt, list(c.u_after)
    c._docked(T2 + 0.001, REST)  # aim[1] ≤ cut
    assert c.tilt is tilt and c.u_after == after and c.aim is not None and not c.stats.get("steer_dock_levels")


def test_leveling_before_the_first_touch_drops_its_reading():
    c = _carried()
    c._level(0.0, REST)  # (from the aim's own start: the ease ends at RAMP, before the touch at 0.1)
    assert c.last is None and c.u_after == [] and c.aim is None
    d = _carried()
    d._level(0.05, REST)  # the ease (to 0.13) runs through the touch at 0.1: U unknown after it, nothing carried
    assert d.last is None and d.u_after == [(0.1, (0, 1), None)]


def test_a_new_plan_without_events_levels_the_tilt():
    c = _steer()
    c.U = (0, 0, np.array([100.0, 0.0]) / (1 + K))
    c._steer_at(_est([100.0, 0.0]), REST, 0.0, 0.15, 0.0, 1000.0, 25.0)
    c.pending = (0.04, REST, [])
    assert c._target(_est([100.0, 0.0]), 0.03, True, np.zeros(1), np.zeros(1)) is None
    assert c.aim is None and max(p.t for p in c.tilt) == pytest.approx(0.04 + RAMP)
    assert c.stats["steer_eventless_levels"] == 1 and not c.stats.get("steer_dock_levels")


def test_early_skipped_for_a_dock_is_counted_apart():
    from catching.plan import flight

    t, zb, _ = flight(300.0, -1000.0, GOLF, 0.0)
    c = _steer()
    c.events = [{"kind": "dock", "t": 0.2}]
    assert c._target(_est([0.0, 0.0], sigma=300.0), 0.0, False, t, zb) is None
    assert c.stats["steer_early_skipped_for_dock"] == 1 and not c.stats.get("steer_early_leveled_for_dock")


def test_pingpongs_low_hop_nulls_u():
    """k ≈ 2/3 (a thin shell): the U-null's (1+k) and the touch law agree as for golf."""
    pp = BALLS["pingpong"]
    assert pp.k == pytest.approx(2 / 3, abs=0.02)  # (a shell of finite thickness: 0.654)
    c = _steer(ball=pp)
    c.U = (0, 0, np.array([100.0, 0.0]) / (1 + pp.k))
    c._steer_at(_est([100.0, 0.0]), Path(25.0, 0.0).cruise(2.0), 0.0, 0.1, 0.0, 1000.0, 25.0)
    m = _n(c, 0.1)
    assert m[0] < 0 and c.last[4] == pytest.approx(np.zeros(2), abs=1e-9)
    for mu in (0.005, 0.4):
        ox, _, wr, _, _ = mirror(0.1, 1.0, math.asin(-m[0]), 0.0, pp.restitution, mu, pp.k)
        assert (float(ox) + pp.k * float(wr)) / (1 + pp.k) == pytest.approx(0.0, abs=5e-3 * 0.1)
