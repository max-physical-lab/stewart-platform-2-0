"""The ball at speed (plant/hit.py, evals/fidelity.py): fast impacts
keep their restitution and take the Hertzian contact time, nothing tunnels,
the parts besides the plate are hit (in the world only where the ball can
reach them), Balance's slow contacts are as they were, the plant flies a
spinning ball as hw/flight.py does, a bounce off the table between
looks is seen, and the numba step agrees with the Python one through
sub-stepped impacts and the parts coming and going."""

import mujoco
import numpy as np
import pytest

from evals import fidelity
from plant import hit
from twin.proxies import DYN
from hw.ball import BALLS, CONTACT_W, damping_ratio
from plant.plant import Plant
from hw.flight import fly
from host.world import world
from tests.helpers import bits

pytestmark = pytest.mark.usefixtures("single_rate")  # the Python plant's bits (tests/conftest.py)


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
    assert bits(p.m.geom_solref[g], before) and p.hits[0] == CONTACT_W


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


@pytest.mark.parametrize("powered", [True, False])
def test_nothing_of_the_machine_is_above_the_plate_inside(powered):
    """hit.before's premise: over the plate's inside and above its top, only the plate can be hit
    (at pose 0, and fallen onto the stops; meshes by their vertices, other geoms by their boxes)."""
    p = Plant("golf", powered=powered)
    p.advance(0.0 if powered else 1.0)
    m, d = p.m, p.d
    mujoco.mj_forward(m, d)
    R, x = p.plate_frame()
    hi = -np.inf
    corners = np.array(np.meshgrid([-1, 1], [-1, 1], [-1, 1])).reshape(3, -1).T
    for g in range(m.ngeom):
        if m.geom(g).name in ("plate", "ball", "table"):
            continue
        if m.geom_type[g] == mujoco.mjtGeom.mjGEOM_MESH:
            k = m.geom_dataid[g]
            v = m.mesh_vert[m.mesh_vertadr[k] : m.mesh_vertadr[k] + m.mesh_vertnum[k]]
        else:
            v = m.geom_aabb[g, :3] + corners * m.geom_aabb[g, 3:]
        loc = (v @ d.geom_xmat[g].reshape(3, 3).T + d.geom_xpos[g] - x) @ R
        inside = np.hypot(loc[:, 0], loc[:, 1]) < m.geom("plate").size[0]
        if inside.any():
            hi = max(hi, loc[inside, 2].max())
    assert hi < p.plate_top * 1e-3 + 1e-6


def test_the_parts_are_in_the_world_only_where_the_ball_can_reach_them():
    p = Plant("golf")
    ct = lambda: int((p.m.geom_contype[p.world.px[0]] & hit.PARTS).max())  # the ball's bit
    px = [g for g in p.world.px[0] if p.m.geom(int(g)).name.startswith("px_")]  # (the table besides)
    assert px and (p.m.geom_contype[px] & DYN).all()  # each other's, always (twin/proxies.py)
    assert p.hits[3] == 0 and ct() == 0  # parked
    p.place_ball((0, 0))
    assert ct() == 2  # in play: Python's own checks (host/world/world.py _let_go) see them
    p.run(p.s + 100)
    assert p.hits[3] == 0 and ct() == 0  # resting inside the plate: the plate alone
    p.release_ball([2000.0, 0, 3000], [0, 0, 0])  # far out
    p.run(p.s + 10)
    assert ct() == 0
    assert p.ball is not None
    top = p.plate_frame()[1][2] * 1e3 + p.plate_top + p.ball.radius_mm
    p.release_ball([150.0, 0, top + 5], [0, 0, 0])  # over the rim
    p.run(p.s + 10)
    assert p.hits[3] == 1 and ct() == 2
    assert (p.m.geom_contype[px] & DYN).all()


def test_the_approach_is_along_the_normal_of_what_it_comes_at():
    p = Plant("golf")
    B, HB = p.ball_consts()
    q, v, xm = p.d.qpos.copy(), np.zeros(p.m.nv), p.d.xmat.copy()
    a, o, pl, top = HB[hit.QADR], HB[hit.DOF], HB[hit.PLATE], B[hit.TOP]
    c, s_ = np.cos(np.radians(15)), np.sin(np.radians(15))
    xm[pl] = [1, 0, 0, 0, c, -s_, 0, s_, c]  # the plate tilted 15° about x
    q[a : a + 3] = p.d.xpos[pl] + xm[pl].reshape(3, 3) @ [0, 0, top + 0.03]
    v[o + 1] = 30.0  # skimming across it at 30 m/s
    x, y, z = hit.local(q, p.d.xpos, xm, a, pl)
    assert hit.approach(q, v, xm, B, HB, x, y, z, 30.0, 1e-4) == pytest.approx(30 * s_)
    v[HB[hit.PDOF] + 3] = 2.0  # the plate turning at 2 rad/s about its x: at y it comes at the ball
    q[a : a + 3] = p.d.xpos[pl] + xm[pl].reshape(3, 3) @ [0, 0.1, top + 0.03]
    x, y, z = hit.local(q, p.d.xpos, xm, a, pl)
    # v·n = −30 sin 15°; the plate there moves along its normal at ω·y, at the ball
    assert hit.approach(q, v, xm, B, HB, x, y, z, 30.0, 1e-4) == pytest.approx(abs(-30 * s_ - 2.0 * y))
    q[a : a + 3] = [0.3, 0, -0.03]  # level with the motor blocks, near the table but not at it
    x, y, z = hit.local(q, p.d.xpos, xm, a, pl)
    v[:] = 0
    v[o] = 15.0
    assert hit.approach(q, v, xm, B, HB, x, y, z, 15.0, 1e-4) == 15.0


def test_a_restored_contact_state_rewrites_the_parts():
    p = Plant("golf")
    assert p.ball is not None
    top = p.plate_frame()[1][2] * 1e3 + p.plate_top + p.ball.radius_mm
    p.release_ball([150.0, 0, top + 5], [0, 0, 0])  # over the rim: the parts in
    p.run(p.s + 10)
    snap = p.snapshot()
    p.place_ball((0, 0))
    p.run(p.s + 100)  # resting inside: out
    assert p.hits[3] == 0
    p.restore(*snap)
    assert p.hits[3] == 1 and p.m.geom_contype[p.world.px[0]].min() == 2


def test_a_bounce_off_the_table_between_looks_is_seen():
    p = Plant("golf")
    p.release_ball([600.0, 0, p.table * 1e3 + 300], [0, 0, -3000.0])  # beside the machine, onto the table
    p.run(p.s + 2000)  # 0.2 s: down and up again
    assert p.ball is not None
    assert p.ball_state()["world"][2] * 1e-3 > p.table + p.ball.radius + world.TABLE_M  # now in the air
    assert world.fell(p) and not p.placed
    assert (
        p.gone is not None and "reached the table" in p.gone["why"] and p.gone["t"] > 0 and len(p.gone["at"]) == 3
    )  # (said: when, where, why)
    p.place_ball((0, 0))
    assert p.gone is None  # (put back: nothing is gone)


@pytest.mark.parametrize(
    "start",
    [
        ((10.0, -5.0), 30.0, (300.0, 0.0, -18000.0)),  # into the plate
        ((120.0, 0.0), 5.0, (4000.0, 0.0, -3000.0)),
    ],
)  # off the rim: the parts come in
def test_fast_and_python_steps_agree_through_sub_stepped_impacts(start):
    ref, fast = Plant("golf", fast=False), Plant("golf")
    for p in (ref, fast):
        p.place_ball(*start)
    for s in range(0, 600, 7):
        for _ in range(7):
            ref.step()
        fast.run(fast.s + 7)
        for name in ("qpos", "qvel", "xfrc_applied"):
            assert bits(getattr(ref.d, name), getattr(fast.d, name)), (s, name)
        assert bits(ref.hits, fast.hits) and bits(ref.m.geom_solref, fast.m.geom_solref), s
        assert np.array_equal(ref.m.geom_contype, fast.m.geom_contype) and np.array_equal(
            ref.m.body_contype, fast.m.body_contype
        )
    assert fast.hits[0] > 2 * CONTACT_W  # it went through a stiffened, sub-stepped contact
    assert start[0][0] < 100 or fast.hits[3] == 1  # off the rim: among the parts
