"""Contact proxies (twin/proxies.py) and their pairs (balance/contacts.py).

Every proxy contains its parts: the viewer's meshes (model.glb) carried into
MuJoCo's own body frames by web/kin-independent home transforms (twin/home),
not by twin/mjcf.layout; a rider (balance/riders.py) also wherever the IK
(space/) puts its parts across the motion space. The pairs are surveyed for the current motion space and
stay apart wherever it reaches. A released plant comes to rest on its stops
with no part through another: the exact-mesh collider (space/trajectory.py)
judges the resting pose, and MuJoCo's own contacts and R1 ranges hold within
their softness.
"""

import xml.etree.ElementTree as ET

import mujoco
import numpy as np
import pytest
from scipy.spatial import ConvexHull

from balance import contacts
from balance.collapse import fall, release
from balance.contacts import ENFORCED, MEET, survey
from balance.plant import Plant
from balance.riders import Riders, pose
from space.trajectory import Walker, place
from twin.home import forward, home_q
from twin.proxies import covering, pieces

MM = 1e-3
TOL_MM = 1e-3  # float32 meshes
SOFT_MM = 0.1  # the stiff contacts' give at rest (solref 0.002)
R1_SOFT_DEG = 0.1  # the R1 range's give at rest
RIDERS = ["rod_yoke", "fork"]  # lumped kin bodies with a rider proxy (each turning with its joint)
YAW = [0, 0, 0, 0, 0, 38.75]  # where streaming yaw stopped live (the safety gate: L5 motor_block)
LIMIT = mujoco.mjtConstraint.mjCNSTR_LIMIT_JOINT


@pytest.fixture(scope="module")
def model(mjcf_path):
    return mujoco.MjModel.from_xml_path(str(mjcf_path))


@pytest.fixture(scope="module")
def riders(model):
    return Riders(model)


def home_transforms(rig) -> dict:
    """part id -> (R, t): CAD -> world with the machine at home."""
    out = {pid: (np.eye(3), np.zeros(3)) for pid in rig["frame"]}
    h = rig["platform"]["home"]
    out |= {pid: (np.asarray(h["R"]), np.asarray(h["t"])) for pid in rig["platform"]["ids"]}
    for g in rig["legs"]:
        x = forward(g, home_q(g))
        for k, kin in enumerate(rig["bodies"]):
            out |= {pid: x[k] for pid in g["bodies"][kin]}
    return out


def outside(model, geom, pts) -> np.ndarray:
    """How far (m) each of `pts` (body frame, m) lies outside the geom (< 0: inside)."""
    g = model.geom(geom)
    rot = np.zeros(9)
    mujoco.mju_quat2Mat(rot, g.quat)
    local = (pts - g.pos) @ rot.reshape(3, 3)
    if g.type[0] == mujoco.mjtGeom.mjGEOM_CAPSULE:
        z = np.clip(local[:, 2], -g.size[1], g.size[1])
        return np.linalg.norm(local - np.c_[0 * z, 0 * z, z], axis=1) - g.size[0]
    if g.type[0] == mujoco.mjtGeom.mjGEOM_CYLINDER:
        return np.maximum(np.linalg.norm(local[:, :2], axis=1) - g.size[0], np.abs(local[:, 2]) - g.size[1])
    assert g.type[0] == mujoco.mjtGeom.mjGEOM_MESH, g.name
    k = model.geom_dataid[g.id]
    hull = ConvexHull(model.mesh_vert[model.mesh_vertadr[k]:model.mesh_vertadr[k] + model.mesh_vertnum[k]])
    return (local @ hull.equations[:, :3].T + hull.equations[:, 3]).max(1)


def test_every_proxy_contains_its_parts(model, riders, rig_json, catalog_json, glb_vertices):
    """At pose 0 (riders at their build pose; test_a_rider_turns_with_its_joint: elsewhere)."""
    d = mujoco.MjData(model)
    pose(model, d, riders)  # pose 0: riders at their build pose
    home = home_transforms(rig_json)
    covered: dict = {}
    for e in catalog_json["parts"]:
        if covering(e["name"]):
            covered.setdefault(covering(e["name"]), []).append(e["id"])
    names = [model.geom(i).name for i in range(model.ngeom)]
    proxies = {g for g in names if g.startswith("px_")}
    assert proxies and proxies <= {g for stem in covered for g in pieces(stem, names)}
    for stem, pids in covered.items():
        geoms = pieces(stem, names)  # a proxy in pieces: their union contains the parts
        assert geoms and len({model.geom_bodyid[model.geom(g).id] for g in geoms}) == 1, stem
        b = d.body(model.geom_bodyid[model.geom(geoms[0]).id])
        R, t = b.xmat.reshape(3, 3), b.xpos
        for pid in pids:
            world = glb_vertices[pid] @ home[pid][0].T + home[pid][1]
            pts = (world * MM - t) @ R
            assert np.min([outside(model, gm, pts) for gm in geoms], axis=0).max() <= TOL_MM * MM, (stem, pid)


def test_pairs_are_proxies_surveyed_for_this_motion_space(mjcf_path, model, motion_space_json):
    texts = {t.get("name"): t.get("data") for t in ET.parse(mjcf_path).iter("text")}
    assert texts.get("contacts") == motion_space_json["signature"], \
        "stewart.xml's contact pairs are not surveyed for motion_space.json: run `npm run space`"
    assert model.npair > 0
    for p in range(model.npair):
        a, b = model.pair_geom1[p], model.pair_geom2[p]
        assert model.geom_bodyid[a] != model.geom_bodyid[b]
        assert {model.geom(a).name, model.geom(b).name} <= \
            {model.geom(i).name for i in range(model.ngeom) if model.geom(i).name.startswith("px_")} | {"plate"}
    assert model.geom("plate").contype[0] == 1 and model.geom("plate").conaffinity[0] == 1  # the ball's contact


def _set(model, d, riders, at, center) -> None:
    """MuJoCo at space/'s placement of a pose (joint qpos = space q, plate frame = Tp·center)."""
    for i, q in enumerate(at["q"]):
        for k, j in enumerate(("A", "Rc", "R1")):
            d.joint(f"{j}{i}").qpos[0] = q[k]
    R, t = np.reshape(at["Tp"]["R"], (3, 3)), np.asarray(at["Tp"]["t"])
    quat = np.zeros(4)
    mujoco.mju_mat2Quat(quat, R.ravel())
    d.joint("plate").qpos[:] = [*((R @ center + t) * MM), *quat]
    pose(model, d, riders)
    mujoco.mj_forward(model, d)


def test_a_build_without_a_rule_s_proxy_is_refused_before_the_survey(mjcf_path, monkeypatch):
    def ran(*_):
        raise AssertionError("the survey started")
    monkeypatch.setattr(contacts, "scenarios", ran)
    root = ET.fromstring(mjcf_path.read_text())
    for parent in root.iter():
        for g in [g for g in parent.findall("geom") if g.get("name", "").startswith("px_crank_hub")]:
            parent.remove(g)
    with pytest.raises(RuntimeError, match=r"no proxy px_crank_hub0, px_crank_hub1, px_crank_hub2, px_crank_hub3, px_crank_hub4, px_crank_hub5: run `npm run assets`"):
        survey(ET.tostring(root, encoding="unicode"))


def test_riders_on_one_model_agree(mjcf_path):
    """A rider's build pose is its mesh's frame, not wherever another Riders
    left its geom: one made after the model was turned places it the same."""
    m = mujoco.MjModel.from_xml_path(str(mjcf_path))
    first = Riders(m)
    assert np.array_equal(m.geom_quat[first.geom], m.mesh_quat[m.geom_dataid[first.geom]])
    d = mujoco.MjData(m)
    a = m.joint("plate").qposadr[0]
    for turn in (0.3, -0.2):
        d.qpos[:] = m.qpos0
        d.qpos[a + 3:a + 7] = [np.cos(turn), 0, 0, np.sin(turn)]  # the plate about z: the rods' gimbals turn
        pose(m, d, first)
        placed = m.geom_quat[first.geom].copy(), m.geom_pos[first.geom].copy()
        pose(m, d, Riders(m))
        assert np.abs(m.geom_quat[first.geom] - placed[0]).max() < 1e-12
        assert np.abs(m.geom_pos[first.geom] - placed[1]).max() < 1e-12


def test_a_rider_turns_with_its_joint(model, riders, rig_json, catalog_json, glb_vertices, motion_space_json):
    """Across the motion space a rider (the yoke on the rod, the fork on the
    plate) holds its parts where space/ puts them (Rr, R3 included), the R2
    axis it carries ⊥ the rod and R3 to 1e-9."""
    rng = np.random.default_rng(7)
    poses = [e["at"][k] for e in motion_space_json["extents"] for k in ("min", "max")]
    poses += list(np.array(motion_space_json["home"]["pose"]) + rng.uniform(-1, 1, (8, 6)) * [20, 20, 20, 10, 10, 30])
    d0, d = mujoco.MjData(model), mujoco.MjData(model)
    mujoco.mj_kinematics(model, d0)  # pose 0: every rider at its build pose
    center, kin = np.asarray(rig_json["platform"]["center"], float), rig_json["bodies"]
    names = {e["id"]: e["name"] for e in catalog_json["parts"]}
    unit = lambda v: np.asarray(v, float) / np.linalg.norm(v)  # noqa: E731
    for at in place(poses):
        assert at["ok"]
        _set(model, d, riders, at, center)
        for g, role in ((g, role) for g in rig_json["legs"] for role in RIDERS):
            geom = model.geom(f"px_{role}{g['index']}")
            b, R, R0 = model.geom_bodyid[geom.id], np.zeros(9), np.zeros(9)
            mujoco.mju_quat2Mat(R, geom.quat)
            mujoco.mju_quat2Mat(R0, riders.q0[list(riders.geom).index(geom.id)])
            turn = R.reshape(3, 3) @ R0.reshape(3, 3).T  # the geom's turn in its body since the build
            x, x0 = forward(g, at["q"][g["index"]]), forward(g, home_q(g))
            axis = {j["name"]: x[k][0] @ unit(j["dir"]) for k, j in enumerate(g["joints"])}
            k2 = next(k for k, j in enumerate(g["joints"]) if j["name"] == "R2")
            r2 = d.xmat[b].reshape(3, 3) @ turn @ d0.xmat[b].reshape(3, 3).T @ x0[k2][0] @ unit(g["joints"][k2]["dir"])
            assert abs(r2 @ axis["Rr"]) < 1e-9 and abs(r2 @ axis["R3"]) < 1e-9, (g["index"], r2 @ axis["Rr"], r2 @ axis["R3"])
            assert np.linalg.norm(np.cross(r2, axis["R2"])) < 1e-6  # space/'s R2, within the loop closure
            Rb, tb = d.xmat[b].reshape(3, 3), d.xpos[b]
            k = kin.index(role)
            for pid in g["bodies"][role]:
                if covering(names[pid]) != geom.name:
                    continue
                world = (glb_vertices[pid] @ x[k][0].T + x[k][1]) * MM
                assert outside(model, geom.name, (world - tb) @ Rb).max() <= TOL_MM * MM, (g["index"], names[pid])


RIDER = ("px_rod_yoke", "px_fork")  # proxies re-posed about their joint (twin/proxies.py rider)


@pytest.fixture(scope="module")
def reached(model, riders, rig_json, motion_space_json):
    """Zero, home and every pose the motion space certified (the extents among
    them) -> [(pose, the proxies' contacts there: (a, b, dist mm))]."""
    poses = [[0.0] * 6, motion_space_json["home"]["pose"]] + [c["pose"] for c in motion_space_json["certified"]]
    d, out = mujoco.MjData(model), []
    for pose, at in zip(poses, place(poses)):
        assert at["ok"], pose
        _set(model, d, riders, at, np.asarray(rig_json["platform"]["center"], float))
        names = [(model.geom(d.contact[c].geom1).name, model.geom(d.contact[c].geom2).name, d.contact[c].dist / MM)
                 for c in range(d.ncon)]
        out.append((pose, [n for n in names if n[0].startswith("px_") or n[1].startswith("px_")]))
    return out


def test_pairs_stay_apart_where_the_motion_space_reaches(reached):
    """No declared pair is in contact (a pair acts within its margin) where
    the motion space reaches, so commanded motion never meets the proxies;
    two riders together are the next test's."""
    for pose, near in reached:
        assert not [n for n in near if not (n[0].startswith(RIDER) and n[1].startswith(RIDER))], (pose, near)


@pytest.mark.xfail(strict=True, reason=(
    "known model defect (docs/simulation.md): at 5 of the 45 poses (zero, home, the 43 certified) two neighbours' rider proxies "
    "overlap, e.g. at (102.532, -9.455, -22.06, -13.368, 3.046, -30.474) px_rod_yoke0 × px_rod_yoke1 by 0.11 mm "
    "while the rod_yoke meshes are 2.04 mm apart (L2×L3, L4×L5 alike: 0.06–0.15 mm against 2.04–2.17 mm): a rider "
    "proxy is the yoke and its half-turn, so it acts inside the margin where the parts do not (a phantom "
    "contact force, unreal physics); native gimbal bodies (rod_yoke on Rr, fork on R3) remove it"))
def test_riders_stay_apart_where_the_motion_space_reaches(reached):
    """The same for two rider proxies together."""
    for pose, near in reached:
        assert not [n for n in near if n[0].startswith(RIDER) and n[1].startswith(RIDER)], (pose, near)


@pytest.fixture(scope="module")
def released(mjcf_path, motion_space_json):
    """Three collapses at rest, and the collider's verdict on where they rest."""
    out = {}
    plant = Plant(ball=None, xml=mjcf_path, powered=False)  # booted unpowered: at zero, every drive released
    out["all six"] = (plant, fall(plant, 3.0))
    home, yaw = place([motion_space_json["home"]["pose"], YAW])
    out["0, 1, 2"] = release(mjcf_path, home, (0, 1, 2), t_max=3.0)  # at home, the others holding
    out["yaw"] = release(mjcf_path, yaw, t_max=3.0)
    runs = [[{"pose": f.poses[-1], "q": f.lows[-1]}] for _, f in out.values()]
    walker = Walker()
    return {k: (*v, walker.run(r, MEET, ENFORCED)[0]) for (k, v), r in zip(out.items(), runs)}


def _rests_on_its_stops(plant, f, seen):
    m, d = plant.m, plant.d
    assert f.rest, f"not at rest after {f.t[-1]:.1f} s: {np.round(f.poses[-1], 2)}"
    crossed = [(h["a"], h["b"]) for h in seen["hits"] if h["kind"] != "joint" and h["d"] == 0]
    assert not crossed, f"parts through each other at rest: {crossed}"
    for h in seen["hits"]:
        if h["kind"] == "joint":
            assert h["joint"] in ENFORCED and abs(h["qDeg"] - h["limitDeg"]) < R1_SOFT_DEG, h
    for c in range(d.ncon):
        con = d.contact[c]
        assert con.dist >= -SOFT_MM * MM, (m.geom(con.geom1).name, m.geom(con.geom2).name, con.dist / MM)
    print(f"rests at {np.round(f.poses[-1], 2)} after {f.t[-1]:.2f} s, cranks {np.round(f.cranks[-1], 1)}; "
          f"contacts {sorted({(m.geom(d.contact[c].geom1).name, m.geom(d.contact[c].geom2).name) for c in range(d.ncon)})}")


def r1_vertex(joint_limits_json) -> float:
    """z (mm) of pose zero's walk straight down where the first R1 meets its
    swept table (the IK; not twin/space.py, whose walk keeps the operational
    error's margin from it)."""
    zs = np.arange(-24.0, -16.0, 0.1)
    slack = []
    for at in place([[0, 0, z, 0, 0, 0] for z in zs]):
        assert at["ok"]
        side = []
        for leg, q in zip(joint_limits_json["table"], at["q"]):
            r1, deg = next(j for j in leg if j["joint"] == "R1"), np.degrees(q[2])
            side += [deg - r1["min"]["q"]] if r1["min"] else []
            side += [r1["max"]["q"] - deg] if r1["max"] else []
        slack.append(min(side))
    k = np.flatnonzero(np.diff(np.sign(slack)))[0]  # slack falls through 0 between zs[k] and zs[k + 1]
    return float(np.interp(0, [slack[k], slack[k + 1]], [zs[k], zs[k + 1]]))  # slack rises with z


def test_released_at_zero_it_lies_on_the_r1_vertex(released, joint_limits_json):
    plant, f, seen = released["all six"]
    _rests_on_its_stops(plant, f, seen)
    vertex = r1_vertex(joint_limits_json)
    assert abs(f.poses[-1][2] - vertex) < 0.05 and np.abs(np.delete(f.poses[-1], 2)).max() < 0.01, (f.poses[-1], vertex)
    d = plant.d
    limited = {plant.m.joint(d.efc_id[c]).name for c in range(d.nefc) if d.efc_type[c] == LIMIT}
    assert limited == {f"R1{i}" for i in range(6)}


@pytest.mark.parametrize("case", ["0, 1, 2", "yaw"])
def test_released_anyhow_it_rests_on_its_stops(released, case):
    _rests_on_its_stops(*released[case])
