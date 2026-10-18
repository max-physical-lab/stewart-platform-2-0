"""Catching building blocks (catching/flight.py, traj.py, impact.py, machine.py): closed forms and invariants."""

import math
from dataclasses import replace

import numpy as np
import pytest

from balance.ball import BALLS
from balance.kin import CrankIK
from catching import impact
from catching.flight import G, aim, crossing, fly
from catching.machine import RPM_K8, crank_rate, heave_cap, heave_table, normal_cap
from catching.traj import G_MM, Path, meet, poly, quintic, quintics

GOLF = BALLS["golf"]


def test_flight_without_drag_is_the_parabola():
    b = replace(GOLF, cd=0.0)
    t, p, v = fly([0, 0, 1.0], [2.0, 0.5, 1.0], b, dt=1e-3, t_max=0.5)
    want = np.array([2.0, 0.5, 1.0]) * t[-1] + np.array([0, 0, 1.0]) + 0.5 * np.array([0, 0, -G]) * t[-1] ** 2
    assert np.abs(p[-1, 0] - want).max() < 1e-12


def test_drag_shortens_and_crossing_interpolates():
    t, p, v = fly([[0, 0, 0.0]] * 2, [[3.0, 0, 3.0]] * 2, BALLS["pingpong"], t_max=1.0, z_stop=-0.01)
    t0, p0, v0 = fly([0, 0, 0.0], [3.0, 0, 3.0], replace(BALLS["pingpong"], cd=0.0), t_max=1.0, z_stop=-0.01)
    c, c0 = crossing(t, p, v, 0.0), crossing(t0, p0, v0, 0.0)
    assert c0["p"][0, 0] == pytest.approx(2 * 3 * 3 / G, abs=1e-4)  # vacuum range 2·vx·vz/g
    assert c["p"][0, 0] < 0.85 * c0["p"][0, 0]  # a ping-pong ball loses > 15 % of its range at 4 m/s


def test_aim_lands_on_the_target():
    o, tgt = np.array([[-2.0, 0, 0.5], [-1.0, 0.3, 0.2]]), np.array([[0, 0, 0.2], [0.1, -0.1, 0.2]])
    s = aim(o, tgt, [45.0, 60.0], GOLF)
    el = np.radians([45.0, 60.0])
    head = (tgt - o)[:, :2] / np.linalg.norm((tgt - o)[:, :2], axis=1, keepdims=True)
    v0 = np.column_stack([head * (s * np.cos(el))[:, None], s * np.sin(el)])
    t, p, v = fly(o, v0, GOLF, z_stop=0.19)
    assert np.abs(crossing(t, p, v, 0.2)["p"][:, :2] - tgt[:, :2]).max() < 1e-4


def test_quintic_meets_both_ends():
    a, b = (1.0, -2.0, 3.0), (-4.0, 5.0, -9.81)
    c = quintic(0.2, 0.5, a, b)
    tau = np.array([[0.0, 0.3]])
    got = [poly(c[None], tau, d)[0] for d in range(3)]
    assert np.allclose([g[0] for g in got], a) and np.allclose([g[1] for g in got], b)
    assert np.allclose(quintics(np.array([0.3]), a, b)[0], c)


def test_path_holds_before_and_after():
    p = Path(10.0, 1.0).to(1.1, (0.0, 0.0, 0.0))
    assert p.at(0.5) == 10.0 and p.at(2.0) == 0.0 and p.at(1.05) == pytest.approx(5.0)


def test_dock_matches_the_ball_and_stays_below():
    t = np.arange(0, 0.4, 1e-4)
    zb, vb = 20.0 - 0.5 * G_MM * t ** 2, -G_MM * t  # dropped from rest 20 mm above a plate at 0
    r = meet(0.0, (0.0, 0.0, 0.0), t, zb, vb, lambda z: np.full(np.shape(z), 800.0), 30000.0)
    assert r is not None and r["a"] == -G_MM
    k = int(round(r["t"] / 1e-4))
    assert r["z"] == pytest.approx(zb[k]) and r["v"] == pytest.approx(vb[k])
    assert r["v_peak"] <= 800.0 and r["acc_peak"] <= 30000.0


def test_dock_is_refused_above_the_speed_cap():
    t = np.arange(0, 0.6, 1e-4)
    zb, vb = 500.0 - 0.5 * G_MM * t ** 2 - 2000 * t, -2000 - G_MM * t  # already 2 m/s down
    assert meet(0.0, (0.0, 0.0, 0.0), t, zb, vb, lambda z: np.full(np.shape(z), 800.0), 30000.0) is None


def test_rebound_and_kill_speed():
    e, v = 0.8, 3.0
    assert impact.rebound(v, 0.0, e) == pytest.approx(e * v)
    assert impact.rebound(v, e * v / (1 + e), e) == pytest.approx(0.0)  # the plate going down at e/(1+e)·v


def test_roll_out_reaches_rolling_at_v_over_1_plus_k():
    b = GOLF
    v = 0.5
    # nearly level: slides to v/(1+k), then rolls on; a 1e-6 rad slope keeps it finite
    gs, gc = G * math.sin(1e-6), G * math.cos(1e-6)
    ts = v / (gs + b.mu * gc * (1 + 1 / b.k))
    v1 = v - (gs + b.mu * gc) * ts
    assert v1 == pytest.approx(v / (1 + b.k), rel=1e-4)
    assert impact.roll_out(v, math.radians(12), b.mu, b.k) < impact.roll_out(v, math.radians(6), b.mu, b.k)


def test_mirror_head_on_kill_and_momentum():
    e, mu, k = 0.8, 0.0, 0.4
    vh, vz = 1.0, 2.0
    th = math.atan2(vh, vz)  # the normal along the incoming velocity
    speed = math.hypot(vh, vz)
    ox, oz, spin, jn, slid = impact.mirror(vh, vz, th, speed * e / (1 + e), e, mu, k)
    assert abs(ox) < 1e-12 and abs(oz) < 1e-12 and jn == pytest.approx(speed)
    ox, oz, spin, jn, slid = impact.mirror(1.0, 2.0, 0.2, 0.3, e, 0.4, k)
    n, tg = np.array([-math.sin(0.2), math.cos(0.2)]), np.array([math.cos(0.2), math.sin(0.2)])
    dv = np.array([ox - 1.0, oz + 2.0])
    assert dv @ n == pytest.approx(jn) and abs(dv @ tg) <= 0.4 * jn + 1e-12  # inside the friction cone


def test_mirror_capability_kills_the_horizontal():
    caps = lambda t: np.full(np.shape(t), 0.7)  # noqa: E731
    r = impact.mirror_capability(np.array([1.0, 6.0]), np.array([3.0, 3.0]), 0.8, 0.4, 0.4, 30.0, caps)
    assert r["ok"][0] and not r["ok"][1]
    assert abs(r["out_x"][0]) <= 0.3 and 0 < r["out_z"][0] <= 2.5


def test_heave_cap_is_the_crank_rate_over_the_steepest_leg(rig_json):
    z = 30.0
    J = CrankIK(rig_json).jacobian(np.array([0, 0, z, 0, 0, 0.0]))
    assert heave_cap(z) == pytest.approx(crank_rate(RPM_K8) / np.abs(J[:, 2]).max(), rel=1e-3)
    zg, v = heave_table()
    assert 20 < zg[v.argmax()] < 50 and v.max() > 750  # fastest mid-stroke, ~0.8 m/s at 1500 RPM
    assert normal_cap(0.0) == pytest.approx(heave_cap(30.0), rel=1e-3) and normal_cap(30.0) < normal_cap(0.0)
