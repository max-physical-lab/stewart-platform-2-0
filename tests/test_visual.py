"""plant/visual.py and plant/sightline.py: the plant without the visual meshes steps the same bits and stands as the full model
does (the table's height), and the camera's sightline against the contact proxies answers as the CAD's shapes would: it never shows
a ball they hide, and hides hardly any they show (#790)."""

import mujoco
import numpy as np
import pytest

import plant.plant as P
import plant.visual as V
from core.units import MM
from hw.camera import unit
from kin.crank import CrankIK
from plant import mjb
from plant import model as pm
from plant.ballworld import lowest
from plant.sensor import Sensor
from plant.sightline import Sightline
from space.scene import home_pose


def _full(inputs: dict) -> mjb.Compiled:
    """The full model, as before plant/visual.py: compiled here, nothing stripped off."""
    strip = V.strip
    try:
        V.strip = lambda spec: None
        return mjb.Compiled(pm.specs(inputs).compile(), None)
    finally:
        V.strip = strip


@pytest.fixture(scope="module")
def plants():
    compiled = mjb.compiled
    try:
        mjb.compiled = _full
        full = P.Plant("golf")
    finally:
        mjb.compiled = compiled
    return full, P.Plant("golf")


def test_the_running_model_has_no_visual_mesh(plants):
    full, plant = plants
    vis = lambda m: sum(m.geom_group[g] == 2 and m.geom_type[g] == mujoco.mjtGeom.mjGEOM_MESH for g in range(m.ngeom))
    assert vis(full.m) > 100 and vis(plant.m) == 0
    assert plant.m.nq == full.m.nq and plant.m.nbody == full.m.nbody
    # what goes is the visual meshes, all of them and nothing else (12-01: 662k of 771k vertices; the buffer 5.7x smaller, not 10x:
    # the collision proxies' convex graphs, 1.6M, stay, more of them since the 108.6 mm crank's pieced proxies)
    shown = {
        int(full.m.geom_dataid[g])
        for g in range(full.m.ngeom)
        if full.m.geom_group[g] == 2 and full.m.geom_type[g] == mujoco.mjtGeom.mjGEOM_MESH
    }
    verts = lambda m, ids: sum(int(m.mesh_vertnum[i]) for i in ids)
    assert plant.m.nmesh == full.m.nmesh - len(shown)
    assert (
        verts(plant.m, range(plant.m.nmesh)) == verts(full.m, set(range(full.m.nmesh)) - shown) < verts(full.m, shown)
    )
    assert plant.m.nbuffer < full.m.nbuffer


def test_the_table_stands_where_the_full_models_world_puts_it(plants):
    full, plant = plants
    assert plant.table == full.table == lowest(full.m) == V.world_lowest(P.ASSETS / "stewart.xml")


def test_a_step_is_the_same_bits(plants):
    states = []
    for p in plants:
        p.f5(np.full(p.n, 0.3), 3000, 0)
        for _ in range(500):
            p.step()
        states.append(np.concatenate([p.d.qpos, p.d.qvel]).tobytes())
    assert states[0] == states[1]


def _meshes_show(sight: Sightline, d: mujoco.MjData, center: np.ndarray) -> bool:
    """The reference: the ray against the full model's CAD shapes (not group 3, the contact geoms standing in for them; alpha < 1 see-through)."""
    groups, gid = np.array([1, 1, 1, 0, 1, 1], np.uint8), np.zeros(1, np.int32)
    u = unit(center - sight.cam.eye)
    p = (sight.cam.eye + sight.START_MM * u) * MM
    while True:
        dist = mujoco.mj_ray(sight.m, d, p, u, groups, True, -1, gid)
        g = int(gid[0])
        if g < 0 or g == sight.ball:
            return True
        if sight.m.geom_rgba[g, 3] >= 1:
            return False
        p = p + (dist + 1e-6) * u


def test_the_camera_sees_no_ball_the_meshes_hide(plants):
    full, plant = plants
    ref, sight, rng = Sensor(full).sight, Sensor(plant).sight, np.random.default_rng(3)
    ik = CrankIK(plant.rig)
    seen = hidden = shown_wrongly = hidden_wrongly = 0
    poses = [home_pose(), *rng.uniform([-18, -18, 12, -10, -10, -12], [18, 18, 52, 10, 10, 12], (7, 6))]
    for (
        pose
    ) in poses:  # the plant drives there (the legs assembled, as the camera meets them); the full model takes its qpos
        plant.f5(ik.solve(pose) * plant.ratio, 600, 0)
        plant.advance(plant.t + 1.2)
        assert np.abs(np.asarray(plant.pose()) - pose).max() < 1.0, pose
        full.d.qpos[:] = plant.view().qpos
        mujoco.mj_kinematics(full.m, full.d)
        R = plant.plate_frame()[0]
        points = sight.cam.eye + rng.uniform([-180, -180, 5], [180, 180, 260], (1200, 3))
        for c in [c for c in points if sight.cam.in_image(sight.cam.project(c, R))][
            :400
        ]:  # (as plant/sensor.py asks: in the image first)
            truth, got = _meshes_show(ref, full.view(), c), sight.visible(plant.view(), c)
            seen, hidden = seen + truth, hidden + (not truth)
            shown_wrongly, hidden_wrongly = shown_wrongly + (got and not truth), hidden_wrongly + (truth and not got)
    assert seen > 300 and hidden > 300  # both outcomes exercised
    assert shown_wrongly == 0 and hidden_wrongly <= 0.01 * (seen + hidden), (
        shown_wrongly,
        hidden_wrongly,
        seen,
        hidden,
    )
