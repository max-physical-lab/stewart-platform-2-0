"""balance/sweep.py: the moving bound covers every motion of a cell (one joint and two on a chain, on a toy),
a swept pair is apart exactly when its path clears, and a real proven pair holds at random joint values."""

import json

import mujoco
import numpy as np

from balance import sweep

CUBE = " ".join(f"{x} {y} {z}" for x in (-.01, .01) for y in (-.01, .01) for z in (-.01, .01))


def _toy(wall_x: float, two: bool = False) -> mujoco.MjModel:
    inner = ('<body name="b" pos="0.06 0 0"><joint name="jb" type="hinge" axis="1 0 0"/>'
             '<geom name="g" type="mesh" mesh="c" pos="0.04 0 0.03"/></body>') if two else \
            '<geom name="g" type="mesh" mesh="c" pos="0.1 0 0"/>'
    return mujoco.MjModel.from_xml_string(f"""<mujoco><asset><mesh name="c" vertex="{CUBE}"/></asset><worldbody>
      <geom name="wall" type="mesh" mesh="c" pos="{wall_x} 0 0"/>
      <body name="a"><inertial pos="0 0 0" mass="1" diaginertia="1 1 1"/><joint name="ja" type="hinge" axis="0 0 1"/>{inner}</body></worldbody></mujoco>""")


def test_the_bound_covers_every_motion_of_a_cell():
    rng = np.random.default_rng(5)
    for two in (False, True):
        m = _toy(0.3, two)
        d, g = mujoco.MjData(m), m.geom("g").id
        js = [m.joint("ja").id] + ([m.joint("jb").id] if two else [])
        for _ in range(300):
            q, h = rng.uniform(-np.pi, np.pi, len(js)), rng.uniform(0, 0.4, len(js))
            d.qpos[:] = 0
            d.qpos[[m.jnt_qposadr[j] for j in js]] = q
            mujoco.mj_kinematics(m, d)
            V, bound = sweep._verts(m, d, g), sweep._bound(m, d, [g], js, h)
            d.qpos[[m.jnt_qposadr[j] for j in js]] = q + rng.uniform(-1, 1, len(js)) * h
            mujoco.mj_kinematics(m, d)
            assert np.linalg.norm(sweep._verts(m, d, g) - V, axis=1).max() <= bound + 1e-12


def test_a_swept_pair_is_apart_exactly_when_its_path_clears():
    for wall_x, apart in ((0.13, True), (0.115, False)):
        m = _toy(wall_x)
        ok, cells, least = sweep.pair_apart(m, mujoco.MjData(m), [m.geom("g").id], [m.geom("wall").id],
                                            [m.joint("ja").id], [])
        assert ok == apart, (wall_x, cells, least)


def test_a_proven_real_pair_holds_at_random_joint_values():
    m = mujoco.MjModel.from_xml_path(str(sweep.ASSETS / "stewart.xml"))
    rig = json.loads((sweep.ASSETS / "rig.json").read_text())
    d, rng, geoms = mujoco.MjData(m), np.random.default_rng(2), sweep._geoms(m)
    a, b = m.body("rod4").id, m.body("fork4").id  # through one leg's Rr and R2: the closest kind (15.5 mm)
    r = sweep.prove(m, d, rig, geoms, a, b)
    assert r is not None
    ok, _, _, js = r
    assert ok and [m.joint(j).name for j in js] == ["Rr4", "R24"]
    ga, gb = geoms[a], geoms[b]
    for _ in range(200):
        mujoco.mj_resetData(m, d)
        for j in range(m.njnt):
            if m.jnt_type[j] == mujoco.mjtJoint.mjJNT_HINGE:
                lo, hi = m.jnt_range[j] if m.jnt_limited[j] else (-np.pi, np.pi)
                d.qpos[m.jnt_qposadr[j]] = rng.uniform(lo, hi)
        mujoco.mj_kinematics(m, d)
        assert min(mujoco.mj_geomDistance(m, d, x, y, 1.0, None) for x in ga for y in gb) > 0, (a, b)


def test_every_eligible_pair_but_crank_and_own_rod_is_proven():
    """The 111 S-side pairs within two joints (cranks of two legs, frame/drive × crank_yoke, along one leg):
    105 apart; each leg's crank × rod touches at R1's widened limit, so it stays collided."""
    m = mujoco.MjModel.from_xml_path(str(sweep.ASSETS / "stewart.xml"))
    out = sweep.proven_apart(m, json.loads((sweep.ASSETS / "rig.json").read_text()))
    assert len(out) == 105 and not any(a == f"crank{i}" and b == f"rod{i}" for a, b in out for i in range(6))
    assert ("crank0", "crank1") in out and ("crank_yoke0", "rod_yoke0") in out
