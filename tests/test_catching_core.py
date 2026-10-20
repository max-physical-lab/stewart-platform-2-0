"""Catching building blocks (catching/flight.py, traj.py, impact.py, machine.py): closed forms and invariants."""

import math
from dataclasses import replace

import numpy as np
import pytest

from balance.ball import BALLS
from balance.kin import CrankIK
from catching import impact
from catching.flight import G, aim, crossing, fly
from catching.machine import RPM, crank_rate, heave_cap, heave_table, normal_cap, tilt_cone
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


def test_crossing_is_nan_where_the_ball_never_gets_there():
    t, p, v = fly([0, 0, 0.0], [1.0, 0, 1.0], GOLF, t_max=0.5)  # apex ~0.05 m
    assert np.isnan(crossing(t, p, v, 0.2)["t"][0])


def test_aim_up_to_a_higher_target():
    o, tgt = np.array([[-2.0, 0, 0.0]]), np.array([[0, 0, 0.5]])
    s = aim(o, tgt, [45.0], GOLF)
    v0 = np.array([[s[0] * math.cos(math.pi / 4), 0, s[0] * math.sin(math.pi / 4)]])
    t, p, v = fly(o, v0, GOLF, z_stop=0.49)
    assert crossing(t, p, v, 0.5)["p"][0, 0] == pytest.approx(0.0, abs=1e-4)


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


def test_touch_cruises_in_and_respects_the_floor():
    t = np.arange(0, 0.5, 1e-4)
    zb, vb = 100.0 - 0.5 * G_MM * t ** 2 - 1500 * t, -1500 - G_MM * t
    cap = lambda z: np.full(np.shape(z), 800.0)  # noqa: E731
    r = meet(0.0, (0.0, 0.0, 0.0), t, zb, vb, cap, 30000.0, end_frac=1.0, lead=0.015)
    assert r is not None
    assert r["v"] == -800.0 and r["t"] - r["t_end"] == pytest.approx(0.015)
    k = int(round(r["t"] / 1e-4))
    assert r["z"] - 800.0 * 0.015 == pytest.approx(zb[k], abs=1e-6)  # the cruise ends at the ball
    floor = zb[k] + 1.0
    late = meet(0.0, (0.0, 0.0, 0.0), t, zb, vb, cap, 30000.0, end_frac=1.0, lead=0.015, z_lim=(floor, np.inf))
    assert late is None or late["t"] < r["t"]  # no contact below the floor
    low = meet(0.0, (0.0, 0.0, 0.0), t, zb, vb, cap, 30000.0, end_frac=1.0, lead=0.015, z_lim=(-np.inf, r["z"] - 1.0))
    assert low is None or low["z"] <= r["z"] - 1.0  # nor a cruise starting above the ceiling


def test_dock_is_refused_above_the_speed_cap():
    t = np.arange(0, 0.6, 1e-4)
    zb, vb = 500.0 - 0.5 * G_MM * t ** 2 - 2000 * t, -2000 - G_MM * t  # already 2 m/s down
    assert meet(0.0, (0.0, 0.0, 0.0), t, zb, vb, lambda z: np.full(np.shape(z), 800.0), 30000.0) is None


def test_rebound_and_kill_speed():
    e, v = 0.8, 3.0
    assert impact.rebound(v, 0.0, e) == pytest.approx(e * v)
    assert impact.rebound(v, e * v / (1 + e), e) == pytest.approx(0.0)  # the plate going down at e/(1+e)·v


def test_roll_out_against_the_ode():
    b, th, v0 = GOLF, math.radians(12), 0.6
    v, w, x, dt = v0, 0.0, 0.0, 1e-6  # w: spin·r; up-slope +
    while v > 0:
        slip = v - w
        f = b.mu * G * math.cos(th) if slip > 1e-9 else None
        if f is None:  # rolling: a = −g sinθ/(1+k)
            a = -G * math.sin(th) / (1 + b.k)
            v, w = v + a * dt, v + a * dt
        else:
            v, w = v - (G * math.sin(th) + f) * dt, w + f / b.k * dt
        x += v * dt
    assert impact.roll_out(v0, th, b.mu, b.k) == pytest.approx(x, rel=1e-3)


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
    ox, oz, spin, jn, slid = impact.mirror(1.0, 2.0, 0.2, 0.3, e, 5.0, k)  # enough friction: it sticks
    vt_after = np.array([ox, oz]) @ tg  # the plate moves along n only
    assert not slid and vt_after - spin == pytest.approx(0.0, abs=1e-12)  # no slip at the contact point


def test_mirror_capability_kills_the_horizontal():
    caps = lambda t: np.full(np.shape(t), 0.7)  # noqa: E731
    r = impact.mirror_capability(np.array([1.0, 6.0]), np.array([3.0, 3.0]), 0.8, 0.4, 0.4, 30.0, caps)
    assert r["ok"][0] and not r["ok"][1]
    assert abs(r["out_x"][0]) <= 0.3 and 0 < r["out_z"][0] <= 2.5


def test_heave_cap_is_the_crank_rate_over_the_steepest_leg(rig_json):
    z = 30.0
    J = CrankIK(rig_json).jacobian(np.array([0, 0, z, 0, 0, 0.0]))
    assert heave_cap(z) == pytest.approx(crank_rate(RPM) / np.abs(J[:, 2]).max(), rel=1e-3)
    zg, v = heave_table()
    assert 20 < zg[v.argmax()] < 50 and v.max() > 1000  # fastest mid-stroke, 1.06 m/s at 0.8 × 2500 RPM
    assert normal_cap(0.0) == pytest.approx(heave_cap(30.0), rel=1e-3) and normal_cap(30.0) < normal_cap(0.0)


def test_stroke_and_cone_come_from_the_motion_space(motion_space_json):
    z = motion_space_json["extents"][2]
    cone = tilt_cone()
    assert cone["z"] == [z["min"], z["max"]] and cone["cone"] == motion_space_json["home"]["cone"]
    zg, _ = heave_table()
    assert zg[0] >= z["min"] and zg[-1] < z["max"]


def test_within_checks_every_planned_limit():
    from catching.machine import z_range
    from catching.oracle import A_PLAN, within
    ok = Path(30.0, 0.0).to(0.1, (10.0, 0.0, 0.0))
    assert within(ok, 0.0)
    assert not within(Path(30.0, 0.0).to(0.1, (z_range()[0] - 1, 0.0, 0.0)), 0.0)  # below the floor
    assert not within(Path(30.0, 0.0).to(0.2, (z_range()[1] + 1, 0.0, 0.0)), 0.0)  # above the ceiling
    assert not within(Path(30.0, 0.0).cruise(0.01).to(0.2, (-400.0, -2000.0, 0.0)), 0.0)  # past V(z) and A_PLAN
    fast = Path(30.0, 0.0).to(0.01, (25.0, 0.0, 0.0))  # 5 mm in 10 ms: ~5.8·10⁴ mm/s² peak
    assert np.abs(fast.span(0.0)[1][2]).max() > A_PLAN and not within(fast, 0.0)
    t, s = ok.span(0.05)
    assert np.allclose(s, [[ok.at(x, d) for x in t] for d in range(3)])


def test_hold_waits_at_rest_for_a_ball_that_stays_above():
    from catching.oracle import try_hold
    t = np.arange(0, 0.2, 1e-4)
    zb = 10.0 - 0.5 * G_MM * t ** 2  # falls from 10 mm above a plate at rest at 0
    path = Path(0.0, 0.0)
    r = try_hold(path, t, zb)
    assert r is not None
    assert r["t"] == pytest.approx(np.sqrt(2 * 10.0 / G_MM), abs=2e-4) and r["z"] == 0.0
    rising = Path(0.0, 0.0).to(0.05, (14.0, 400.0, 0.0))  # braking to rest it rises 4 mm into a ball 3 mm above
    assert try_hold(rising, t + 0.05, zb - 7.0 + 14.0) is None


def test_the_dock_ceiling_counts_the_planners_ramp():
    from catching.drop import dock_ceiling
    from catching.traj import ramp_time
    V, A = 800.0, 30000.0
    ramp = Path(0.0, 0.0)  # from rest to V (falling) over ramp_time: the planners' smoothstep
    T = ramp_time(V, A)
    ramp.to(T, (-V * T / 2, -V, 0.0))
    _, (z, v, a) = ramp.span(0.0, 1e-5)
    assert np.abs(a).max() == pytest.approx(A, rel=1e-3)
    c = -z[-1] * A / V ** 2  # its distance in units of V²/A
    assert c == pytest.approx(0.75, rel=1e-3)
    assert dock_ceiling(V / 1e3, A / 1e3, c) == pytest.approx((V ** 2 / (2 * G_MM) + z[-1]) / 1e3, rel=1e-6)


def test_the_catching_numbers_that_were_written_twice_are_read_from_their_owners():
    """A34: home's z is motion_space.json's, the camera latency balance/sensor.py CameraSpec's (the values were 30 and 0.02
    in five files); the defaults follow the assets."""
    from balance.sensor import CameraSpec  # noqa: PLC0415
    from catching import observe, oracle  # noqa: PLC0415
    from catching.machine import home_z  # noqa: PLC0415

    assert home_z() == tilt_cone()["home"][2]
    assert oracle.LATENCY == observe.LATENCY == CameraSpec().latency
    assert normal_cap(10.0) == normal_cap(10.0, home_z())


def test_every_catching_module_imports():
    """A4: catching/tilt.py imported modules and called methods that were gone, and nothing imported it."""
    import importlib  # noqa: PLC0415
    import pkgutil  # noqa: PLC0415

    import catching  # noqa: PLC0415

    names = [m.name for m in pkgutil.iter_modules(catching.__path__)]
    assert "tilt" in names
    for name in names:
        importlib.import_module(f"catching.{name}")
