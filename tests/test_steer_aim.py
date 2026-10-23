"""catching/steer.py's aim: the contact the heave in force meets (EARLY), the rolling speed U its aims track (the tilt's
normal impulse changes it by (1+e)·v_rel·n/(1+k), friction does not: impact.mirror's touch law), and θ's reading
(after the next flight is seen well, across the slip only)."""

import math
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from balance.ball import BALLS
from catching.impact import mirror
from catching.plan import flight
from catching.steer import GAIN, SteerCatch, meets
from catching.traj import Path

GOLF = BALLS["golf"]


def test_meets_a_resting_plate_when_the_fall_reaches_it():
    t, zb, _ = flight(300.0, 0.0, GOLF, 0.0)
    tc = meets(Path(25.0, 0.0).cruise(0.05), t, zb, 0.0)
    assert tc is not None and zb[np.searchsorted(t, tc)] <= 25.0 < zb[np.searchsorted(t, tc) - 1]
    assert tc == pytest.approx(math.sqrt(2 * 275.0 / 9810.0), abs=0.01)  # (drag: a little later than free fall)


def test_meets_a_plate_that_moves_and_none_past_the_flight():
    t, zb, _ = flight(300.0, 0.0, GOLF, 0.0)
    down = Path(25.0, 0.0).to(0.2, (-15.0, 0, 0))  # the plate drops away: the ball meets it later than at rest
    still = meets(Path(25.0, 0.0).cruise(0.05), t, zb, 0.0)
    moved = meets(down, t, zb, 0.0)
    assert still is not None and moved is not None and moved > still
    assert meets(Path(25.0, 0.0), t, zb, t[-1] + 0.1) is None


@pytest.mark.parametrize("deg", [1.0, 4.0])
@pytest.mark.parametrize("mu", [0.005, 0.4])  # slid through, stuck
def test_the_tilt_changes_u_by_its_normal_impulse_alone(deg, mu):
    """U = (v + k·ωr)/(1+k) after a touch = before + J_n·n_x/(1+k), whatever friction did (impact.mirror's law; its
    tangent leans by θ: the small-angle reading is good to ~θ²)."""
    th, vh, k = math.radians(deg), 0.5, GOLF.k
    ox, _, wr, jn, slid = mirror(vh, 4.0, th, 0.0, 0.8, mu, k)
    assert bool(slid) == (mu < 0.01)
    u_in, u_out = vh / (1 + k), (float(ox) + k * float(wr)) / (1 + k)
    assert u_out == pytest.approx(u_in - float(jn) * math.sin(th) / (1 + k), abs=5e-3 * vh)


def _steer(**kw) -> Any:
    c: Any = SteerCatch.__new__(SteerCatch)
    c.theta, c.last, c.learn, c.U = np.zeros(2), None, None, None
    c.flight = SimpleNamespace(resets=0, bounces=1)
    c.spec = SimpleNamespace(n_min=3, sigma_vz=80.0)
    c.ball = SimpleNamespace(restitution=0.8)
    for k_, v in kw.items():
        setattr(c, k_, v)
    return c


def _est(vel, n=5, sigma=50.0):
    return {"bounces": 1, "n": n, "sigma_vz": sigma, "vel": np.array([*vel, 0.0])}


def test_theta_waits_for_a_well_seen_flight_then_reads_across_the_slip_only():
    v_l, n_cmd, v_rel = np.array([0.0, 500.0]), np.array([0.0, -0.05]), 4000.0
    c = _steer(last=((0, 0), v_l, n_cmd, v_rel, np.array([0.0, 50.0])))
    c._learn(_est([0.0, 500.0], n=1))  # the first estimate after the bounce: still the incoming velocity
    assert np.all(c.theta == 0.0) and c.learn is not None and c.U == (0, 1, pytest.approx(np.array([0.0, 50.0])))
    k = 1.8 * v_rel
    level = np.array([0.01, 0.0])  # across the slip (x) the next flight shows the level; along it (y) friction too
    seen = v_l + k * (n_cmd + level) + np.array([0.0, -120.0])
    c._learn(_est(seen))
    assert c.theta[0] == pytest.approx(GAIN * level[0]) and c.theta[1] == pytest.approx(0.0, abs=1e-12)
    assert c.learn is None


def test_theta_drops_a_reading_two_bounces_on():
    c = _steer(learn=((0, 0), np.zeros(2), np.zeros(2), 1000.0, np.zeros(2)))
    c.flight.bounces = 2
    c._learn({**_est([10.0, 0.0]), "bounces": 2})
    assert c.learn is None and np.all(c.theta == 0.0)
