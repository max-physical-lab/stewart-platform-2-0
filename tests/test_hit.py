"""The ball at speed (balance/hit.py, balance/fidelity.py): fast impacts
keep their restitution and take the Hertzian contact time, nothing tunnels,
the parts besides the plate are hit, Balance's slow contacts are as they
were, the plant flies a spinning ball as catching/flight.py does, and the
numba step agrees with the Python one through sub-stepped impacts."""

import numpy as np
import pytest

from balance import fidelity, hit
from balance.ball import BALLS, CONTACT_W, damping_ratio
from balance.plant import Plant
from catching.flight import fly


def _bits(a, b) -> bool:
    return np.array_equal(np.asarray(a).view(np.int64), np.asarray(b).view(np.int64))


def test_balance_speeds_keep_the_contact_spring():
    for b in BALLS.values():
        z = damping_ratio(b.restitution)
        assert hit.omega(hit.V_SOFT, CONTACT_W, z, b.tau, b.tau_v) == CONTACT_W
        assert hit.omega(30.0, CONTACT_W, z, b.tau, b.tau_v) > 3 * CONTACT_W if b.name == "golf" else True
    assert hit.subs(CONTACT_W, 1e-4) == 1 and hit.subs(6400.0, 1e-4) == 4
    p = Plant("golf")
    g = p.m.geom("ball").id
    before = p.m.geom_solref[g].copy()
    p.place_ball((20, 0), 30.0, (100.0, 0, 0))  # one of Balance's drops (≤ 0.9 m/s): the spring it always had
    p.run(p.s + 3000)
    assert _bits(p.m.geom_solref[g], before) and p.hits[0] == CONTACT_W


@pytest.mark.parametrize("name,v", [("golf", 33.0), ("golf", 9.0), ("pingpong", 9.0)])
def test_a_fast_impact_on_a_rigid_face_keeps_e_and_the_hertzian_time(name, v):
    r = fidelity.face(name, v)
    assert r["e"] == pytest.approx(BALLS[name].restitution, abs=0.03)
    assert r["e"] == pytest.approx(r["spring"]["e"], abs=0.02)
    assert r["time_ms"] == pytest.approx(r["nominal"]["hertz_ms"], rel=0.03)
    assert r["depth_mm"] == pytest.approx(r["spring"]["depth_mm"], rel=0.06)


def test_a_golf_ball_at_terminal_speed_does_not_tunnel_through_the_plate():
    r = fidelity.plate("golf", 33.0)
    assert r["above"] and r["depth_mm"] < 6 and r["e"] == pytest.approx(0.8, abs=0.04)
    assert r["plate_dz_mm"] > 0.5 and r["load"] == pytest.approx(1.0)  # it knocks the plate: the drives saturate


@pytest.mark.parametrize("target", ["px_rod0", "px_rod_yoke_a0", "px_top_plate"])
def test_the_ball_hits_the_parts_besides_the_plate(target):
    r = fidelity.part("golf", target, 15.0)
    assert r["first"].startswith(target) and r["bounced"] and r["depth_mm"] < 4
    if target == "px_top_plate":  # fixed to the world: the ball's own e
        assert r["v_normal_out"] / 15.0 == pytest.approx(0.8, abs=0.05)


def test_the_plant_flies_a_spinning_ball_as_the_flight_model_does():
    p = Plant("pingpong")
    p0, v0, w = np.array([2000.0, 0, 3000]), np.array([-3000.0, 1000, 2000]), np.array([0.0, 150, 80])
    p.release_ball(p0, v0, w)
    p.run(p.s + 3000)  # 0.3 s, far from the machine
    t, pos, _ = fly(p0 * 1e-3, v0 * 1e-3, BALLS["pingpong"], dt=1e-4, t_max=0.3, spin=w)
    got = p.ball_state()["world"]
    assert np.linalg.norm(got - pos[-1, 0] * 1e3) < 0.5  # mm
    plain = fly(p0 * 1e-3, v0 * 1e-3, BALLS["pingpong"], dt=1e-4, t_max=0.3)[1][-1, 0] * 1e3
    assert np.linalg.norm(got - plain) > 20  # the lift is there


def test_fast_and_python_steps_agree_through_sub_stepped_impacts():
    ref, fast = Plant("golf", fast=False), Plant("golf")
    for p in (ref, fast):
        p.place_ball((10.0, -5.0), 30.0, (300.0, 0.0, -18000.0))
    for s in range(0, 600, 7):
        for _ in range(7):
            ref.step()
        fast.run(fast.s + 7)
        for name in ("qpos", "qvel", "xfrc_applied"):
            assert _bits(getattr(ref.d, name), getattr(fast.d, name)), (s, name)
        assert _bits(ref.hits, fast.hits) and _bits(ref.m.geom_solref, fast.m.geom_solref), s
    assert fast.hits[0] > 2 * CONTACT_W  # it went through a stiffened, sub-stepped contact
