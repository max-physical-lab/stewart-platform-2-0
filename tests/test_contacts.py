"""Contact proxies (twin/proxies.py) and their check (evals/contacts.py).

Every proxy contains its parts: the viewer's meshes (model GLB) carried into
MuJoCo's own body frames by the home transforms (twin/home),
not by twin/mjcf.layout; the gimbal's yoke and fork, on their own joints,
also wherever the IK (space/) puts them across the motion space. Every proxy collides with every other but the
designed exclusions, the model is checked for the current motion space, and no two meet wherever it reaches. A
released or dragged plant passes no part through another and comes to rest on its stops
with no part through another: the exact-mesh collider (space/trajectory.py)
judges the resting pose, and MuJoCo's own contacts (plant/through.py REST_MM) and R1 ranges hold within
their softness.
"""

import xml.etree.ElementTree as ET

import mujoco
import numpy as np
import pytest
from scipy.spatial import ConvexHull

from core.rig import zero_placement_of
from evals import contacts
from evals.collapse import fall, release
from evals.contacts import MEET, enforced, survey
from plant.plant import Plant
from plant.through import REST_MM
from space.trajectory import Walker, place
from twin.home import forward, home_q
from twin.proxies import DYN, PAD, TOL, covering, pieces

MM = 1e-3
TOL_MM = 1e-3  # float32 meshes
# Two proxies meet early by at most what each grew past its part: PAD, and a hull's planes overstep the grown hull by ≤ tol on a hull
# grown by PAD + tol (twin/outer.py, twin/proxies.py). Parts closer than that (same-leg rod_yoke clamps and the mount's lower plate,
# 0.287 mm by design, issue #298) make their proxies touch: the conservatism of a proxy, not a fault, as long as the parts stay apart.
EARLY_MM = 2 * (PAD + 2 * TOL)
R1_SOFT_DEG = 0.1  # the R1 range's give at rest
GIMBAL = ["rod_yoke", "fork"]  # the upper gimbal's bodies: turning on Rr, and on R2 and R3
LIMIT = mujoco.mjtConstraint.mjCNSTR_LIMIT_JOINT

YAW = [0, 0, 0, 0, 0, 38.75]  # where streaming yaw stopped live: released there, the machine collapses


@pytest.fixture(scope="module")
def model(mjcf_path):
    return mujoco.MjModel.from_xml_path(str(mjcf_path))


def home_transforms(rig) -> dict:
    """part id -> (R, t): CAD -> world with the machine at home."""
    out = {pid: (np.eye(3), np.zeros(3)) for pid in rig["frame"]}
    h = zero_placement_of(rig)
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
    if g.type[0] == mujoco.mjtGeom.mjGEOM_CYLINDER:
        return np.maximum(np.linalg.norm(local[:, :2], axis=1) - g.size[0], np.abs(local[:, 2]) - g.size[1])
    assert g.type[0] == mujoco.mjtGeom.mjGEOM_MESH, g.name
    k = model.geom_dataid[g.id]
    hull = ConvexHull(model.mesh_vert[model.mesh_vertadr[k] : model.mesh_vertadr[k] + model.mesh_vertnum[k]])
    return (local @ hull.equations[:, :3].T + hull.equations[:, 3]).max(1)


def test_every_proxy_contains_its_parts(model, rig_json, catalog_json, glb_vertices):
    """At pose 0 (test_the_gimbal_turns_on_its_own_joints: elsewhere)."""
    d = mujoco.MjData(model)
    mujoco.mj_kinematics(model, d)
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


def test_every_proxy_collides_but_by_design(model):
    """No declared pairs: every proxy and the plate's legs disk (plate.legs, grown as a proxy) collide (bit DYN); the plate's exact disk
    is the ball's alone (bit 1, never DYN); excluded only a crank and its drive (the bore), each mount and the plate, every two mounts
    (welded rigid to it)."""
    assert model.npair == 0
    px = [i for i in range(model.ngeom) if model.geom(i).name.startswith("px_")] + [model.geom("plate.legs").id]
    assert all(model.geom_contype[g] & DYN and model.geom_conaffinity[g] & DYN for g in px)
    ball = model.geom("plate")
    assert ball.contype[0] == 1 and ball.conaffinity[0] == 1  # the ball's contact
    body = lambda s: model.body(int(s)).name
    got = {tuple(sorted((body(e >> 16), body(e & 0xFFFF)))) for e in model.exclude_signature.tolist()}
    want = {tuple(sorted((f"crank{i}", f"drive{i}"))) for i in range(6)} | {(f"mount{i}", "plate") for i in range(6)}
    want |= {(f"mount{a}", f"mount{b}") for a in range(6) for b in range(a + 1, 6)}
    assert got == want


def _set(model, d, rig, at) -> None:
    """MuJoCo at space/'s placement of a pose (joint qpos = space q, every
    leg joint; plate frame = Tp·center)."""
    center = np.asarray(rig["platform"]["center"], float)
    for i, q in enumerate(at["q"]):
        for k, j in enumerate(rig["legs"][i]["joints"]):
            d.joint(f"{j['name']}{i}").qpos[0] = q[k]
    R, t = np.reshape(at["Tp"]["R"], (3, 3)), np.asarray(at["Tp"]["t"])
    quat = np.zeros(4)
    mujoco.mju_mat2Quat(quat, R.ravel())
    d.joint("plate").qpos[:] = [*((R @ center + t) * MM), *quat]
    mujoco.mj_forward(model, d)


def test_a_build_without_a_rule_s_proxy_is_refused_before_the_survey(mjcf_path, monkeypatch, tmp_path):
    def ran(*_):
        raise AssertionError("the survey started")

    monkeypatch.setattr(contacts, "scenarios", ran)
    root = ET.fromstring(mjcf_path.read_text())
    for parent in root.iter():
        for g in [g for g in parent.findall("geom") if g.get("name", "").startswith("px_crank_hub")]:
            parent.remove(g)
    (path := tmp_path / "stewart.xml").write_text(ET.tostring(root, encoding="unicode"))
    with pytest.raises(
        RuntimeError,
        match=r"no proxy px_crank_hub0, px_crank_hub1, px_crank_hub2, px_crank_hub3, px_crank_hub4, px_crank_hub5: run `npm run assets`",
    ):
        survey(path)


def test_the_gimbal_turns_on_its_own_joints(model, rig_json, catalog_json, glb_vertices, motion_space_json):
    """Across the motion space, at the IK's (space/) joint angles, every leg's weld is
    closed: the yoke and fork are where the IK puts them (Rr, R2, R3 are
    the model's joints) and their proxies hold their parts."""
    rng = np.random.default_rng(7)
    poses = [e["at"][k] for e in motion_space_json["extents"] for k in ("min", "max")]
    poses += list(np.array(motion_space_json["home"]["pose"]) + rng.uniform(-1, 1, (8, 6)) * [20, 20, 20, 10, 10, 30])
    d, kin = mujoco.MjData(model), rig_json["bodies"]
    names = {e["id"]: e["name"] for e in catalog_json["parts"]}
    geoms = [model.geom(i).name for i in range(model.ngeom)]
    for at in place(poses):
        assert at["ok"]
        _set(model, d, rig_json, at)
        for g in rig_json["legs"]:
            i = g["index"]
            a, b = d.site(f"tip{i}"), d.site(f"up{i}")
            assert np.linalg.norm(a.xpos - b.xpos) / MM < 1e-6, i
            assert np.abs(a.xmat - b.xmat).max() < 1e-9, i
            x = forward(g, at["q"][i])
            for role in GIMBAL:
                body, k = d.body(f"{role}{i}"), kin.index(role)
                Rb, tb = body.xmat.reshape(3, 3), body.xpos
                assert np.linalg.norm(tb / MM - x[k][1]) < 1e-6 and np.abs(Rb - x[k][0]).max() < 1e-9
                held = [pid for pid in g["bodies"][role] if covering(names[pid])]  # a spacer has none
                assert held, (role, i)
                for pid in held:
                    world = (glb_vertices[pid] @ x[k][0].T + x[k][1]) * MM
                    stem = covering(names[pid])
                    assert stem is not None
                    px = pieces(stem, geoms)  # one per half: px_rod_yoke_a<i>.<k>, …
                    assert (
                        px and np.min([outside(model, g, (world - tb) @ Rb) for g in px], axis=0).max() <= TOL_MM * MM
                    ), (i, names[pid])


def test_pairs_stay_apart_where_the_motion_space_reaches(model, rig_json, motion_space_json):
    """Zero, home and every pose the motion space certified (the extents among
    them): no two parts meet (the exact-mesh collider), and two proxies overlap by
    no more than both grew past their parts (EARLY_MM): commanded motion meets a
    proxy only by its designed conservatism (issue #298).
    The upper gimbal's included: its proxies turn with their own joints (one per
    half: a hull of both halves filled the space a neighbour's yoke passes through)."""
    poses = [[0.0] * 6, motion_space_json["home"]["pose"]] + [c["pose"] for c in motion_space_json["certified"]]
    d, walker = mujoco.MjData(model), Walker()
    for pose, at in zip(poses, place(poses), strict=True):
        assert at["ok"], pose
        _set(model, d, rig_json, at)
        (seen,) = walker.run([{"pose": pose, "joints": at["q"]}], EARLY_MM, enforced(model))
        parts = [h for h in seen["hits"] if h["kind"] != "joint"]
        assert not [h for h in parts if h["d"] == 0], (
            pose,
            "parts meet",
            [(h["a"], h["b"]) for h in parts if h["d"] == 0],
        )
        for c in range(
            d.ncon
        ):  # deeper than both proxies grew: the parts cross, or a proxy is fatter than its rule allows
            a, b, gap = model.geom(d.contact[c].geom1).name, model.geom(d.contact[c].geom2).name, d.contact[c].dist / MM
            assert not (a.startswith("px_") or b.startswith("px_")) or -gap <= EARLY_MM, (pose, a, b, gap)


@pytest.fixture(scope="module")
def released(mjcf_path, motion_space_json):
    """Three collapses at rest, and the collider's verdict on where they rest."""
    out = {}
    plant = Plant(
        ball=None, xml=mjcf_path, powered=False, hold=0.0
    )  # booted unpowered: at zero, every drive released, free (the worst case)
    out["all six"] = (plant, fall(plant, 3.0))
    home, yaw = place([motion_space_json["home"]["pose"], YAW])
    out["0, 1, 2"] = release(mjcf_path, home, (0, 1, 2), t_max=3.0)  # at home, the others holding
    out["yaw"] = release(mjcf_path, yaw, t_max=3.0)
    runs = [[{"pose": f.poses[-1], "q": f.lows[-1]}] for _, f in out.values()]
    walker = Walker()
    return {k: (*v, walker.run(r, MEET, enforced(plant.m))[0]) for (k, v), r in zip(out.items(), runs, strict=True)}


def _rests_on_its_stops(plant, f, seen):
    m, d = plant.m, plant.d
    assert f.rest, f"not at rest after {f.t[-1]:.1f} s: {np.round(f.poses[-1], 2)}"
    crossed = [(h["a"], h["b"]) for h in seen["hits"] if h["kind"] != "joint" and h["d"] == 0]
    assert not crossed, f"parts through each other at rest: {crossed}"
    for h in seen["hits"]:
        if h["kind"] == "joint":
            assert h["joint"] in enforced(m) and abs(h["qDeg"] - h["limitDeg"]) < R1_SOFT_DEG, h
    for c in range(d.ncon):
        con = d.contact[c]
        assert con.dist >= -REST_MM * MM, (
            m.geom(con.geom1).name,
            m.geom(con.geom2).name,
            con.dist / MM,
        )  # plant/through.py's bound
    print(
        f"rests at {np.round(f.poses[-1], 2)} after {f.t[-1]:.2f} s, cranks {np.round(f.cranks[-1], 1)}; "
        f"contacts {sorted({(m.geom(d.contact[c].geom1).name, m.geom(d.contact[c].geom2).name) for c in range(d.ncon)})}"
    )


def r1_vertex(joint_limits_json) -> float:
    """z (mm) of pose zero's walk straight down where the first R1 meets its
    swept table (the IK; not space/runtime.py, whose walk keeps the operational
    error's margin from it)."""
    zs = np.arange(
        -60.0, 0.0, 0.1
    )  # (the whole walk down a crank reaches: the vertex moves with the geometry, -30.2 mm on 11-30's)
    slack = []
    for at in place([[0, 0, z, 0, 0, 0] for z in zs]):
        assert at["ok"]
        side = []
        for leg, q in zip(joint_limits_json["table"], at["q"], strict=True):
            r1, deg = next(j for j in leg if j["joint"] == "R1"), np.degrees(q[2])
            side += [deg - r1["min"]["q"]] if r1["min"] else []
            side += [r1["max"]["q"] - deg] if r1["max"] else []
        slack.append(min(side))
    cross = np.flatnonzero(np.diff(np.sign(slack)))
    assert cross.size, f"no R1 meets its table on the walk down to {zs[0]} mm"
    k = cross[0]  # slack falls through 0 between zs[k] and zs[k + 1]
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
