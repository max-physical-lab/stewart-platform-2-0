"""balance/visual.py: the plant without the visual meshes steps the same bits and sees and stands as
the full model does — the camera's occlusion on rays across random configurations (legs and mounts
through the line of sight), the table's height."""

import mujoco
import numpy as np
import pytest

import balance.plant as P
from balance.ballworld import lowest
from balance.sensor import Sensor


@pytest.fixture(scope="module")
def plants():
    split = P.split
    try:
        P.split = lambda spec: None  # the full model, as before balance/visual.py
        full = P.Plant("golf")
    finally:
        P.split = split
    return full, P.Plant("golf")


def test_the_split_model_has_no_visual_mesh_and_builds_its_own_lazily(plants):
    full, split = plants
    vis = lambda m: sum(m.geom_group[g] == 2 and m.geom_type[g] == mujoco.mjtGeom.mjGEOM_MESH for g in range(m.ngeom))  # noqa: E731
    assert vis(full.m) > 100 and vis(split.m) == 0 and full.visual is None and split.visual.m is None
    assert split.m.nq == full.m.nq and split.m.nbody == full.m.nbody
    assert split.m.nbuffer < full.m.nbuffer / 10


def test_the_table_stands_where_the_full_models_world_puts_it(plants):
    full, split = plants
    assert split.table == full.table == lowest(full.m) == P.world_lowest(P.ASSETS / "stewart.xml")


def test_a_step_is_the_same_bits(plants):
    states = []
    for p in plants:
        p.f5(np.full(p.n, 0.3), 3000, 0)
        for _ in range(500):
            p.step()
        states.append(np.concatenate([p.d.qpos, p.d.qvel]).tobytes())
    assert states[0] == states[1]


def test_the_camera_sees_what_it_saw(plants):
    full, split = plants
    eyes, rng = [Sensor(full).sight, Sensor(split).sight], np.random.default_rng(3)
    lo, hi = full.m.jnt_range[:, 0], full.m.jnt_range[:, 1]
    hinge = [j for j in range(full.m.njnt) if full.m.jnt_type[j] == mujoco.mjtJoint.mjJNT_HINGE]
    seen = hidden = 0
    for k in range(8):
        q = full.d.qpos.copy()
        for j in hinge if k else ():
            q[full.m.jnt_qposadr[j]] = rng.uniform(*((lo[j], hi[j]) if full.m.jnt_limited[j] else (-np.pi, np.pi)))
        for p in plants:
            p.d.qpos[:] = q
            mujoco.mj_kinematics(p.m, p.d)
        for c in eyes[0].cam.eye + rng.uniform([-180, -180, 5], [180, 180, 260], (150, 3)):
            a = eyes[0].visible(full.d, c)
            assert eyes[1].visible(split.d, c) == a, (k, c)
            seen, hidden = seen + a, hidden + (not a)
    assert seen > 100 and hidden > 100  # both outcomes exercised
