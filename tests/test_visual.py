"""plant/visual.py: the plant without the visual meshes steps the same bits and sees and stands as
the full model does — the camera's occlusion on rays across random configurations (legs and mounts
through the line of sight), the table's height."""

import mujoco
import numpy as np
import pytest

import plant.plant as P
import plant.visual as V
from plant import mjb
from plant import model as pm
from plant.ballworld import lowest
from plant.sensor import Sensor


def _full(inputs: dict) -> mjb.Compiled:
    """The full model, as before plant/visual.py: compiled here, nothing split off."""
    split = V.split
    try:
        V.split = lambda spec: None
        return mjb.Compiled(pm.specs(inputs)[0].compile(), None, None)
    finally:
        V.split = split


@pytest.fixture(scope="module")
def plants():
    compiled = mjb.compiled
    try:
        mjb.compiled = _full
        full = P.Plant("golf")
    finally:
        mjb.compiled = compiled
    return full, P.Plant("golf")


def test_the_split_model_has_no_visual_mesh_and_builds_its_own_lazily(plants):
    full, split = plants
    vis = lambda m: sum(m.geom_group[g] == 2 and m.geom_type[g] == mujoco.mjtGeom.mjGEOM_MESH for g in range(m.ngeom))
    assert vis(full.m) > 100 and vis(split.m) == 0 and full.visual is None and split.visual.m is None
    assert split.m.nq == full.m.nq and split.m.nbody == full.m.nbody
    # what goes is the visual meshes, all of them and nothing else (12-01: 662k of 771k vertices; the buffer 5.7x smaller, not 10x:
    # the collision proxies' convex graphs, 1.6M, stay, more of them since the 108.6 mm crank's pieced proxies)
    shown = {int(full.m.geom_dataid[g]) for g in range(full.m.ngeom) if full.m.geom_group[g] == 2 and full.m.geom_type[g] == mujoco.mjtGeom.mjGEOM_MESH}
    verts = lambda m, ids: sum(int(m.mesh_vertnum[i]) for i in ids)
    assert split.m.nmesh == full.m.nmesh - len(shown)
    assert verts(split.m, range(split.m.nmesh)) == verts(full.m, set(range(full.m.nmesh)) - shown) < verts(full.m, shown)
    assert split.m.nbuffer < full.m.nbuffer


def test_the_table_stands_where_the_full_models_world_puts_it(plants):
    full, split = plants
    assert split.table == full.table == lowest(full.m) == V.world_lowest(P.ASSETS / "stewart.xml")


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
