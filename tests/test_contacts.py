"""Contact proxies (twin/proxies.py) and their check (balance/contacts.py).

Every proxy contains its parts: the viewer's meshes (model.glb) carried into
MuJoCo's own body frames by web/kin-independent home transforms (twin/home),
not by twin/mjcf.layout; the gimbal's yoke and fork, on their own joints,
also wherever the IK (space/) puts them across the motion space. Every proxy collides with every other but the
designed exclusions, the model is checked for the current motion space, and no two meet wherever it reaches. A
released or dragged plant passes no part through another and comes to rest on its stops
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
from balance.collapse import drag, fall, release
from balance.contacts import MEET, enforced, survey
from balance.through import OVERHANG, SINK_MM, judge, samples, sink_mm
from balance.plant import Plant
from space.trajectory import Walker, place
from twin.home import forward, home_q
from tests.session import YAW
from twin.proxies import DYN, covering, pieces

MM = 1e-3
TOL_MM = 1e-3  # float32 meshes
SOFT_MM = 0.1  # the stiff contacts' give at rest (solref 0.002)
R1_SOFT_DEG = 0.1  # the R1 range's give at rest
GIMBAL = ["rod_yoke", "fork"]  # the upper gimbal's bodies: turning on Rr, and on R2 and R3
LIMIT = mujoco.mjtConstraint.mjCNSTR_LIMIT_JOINT


@pytest.fixture(scope="module")
def model(mjcf_path):
    return mujoco.MjModel.from_xml_path(str(mjcf_path))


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
    if g.type[0] == mujoco.mjtGeom.mjGEOM_CYLINDER:
        return np.maximum(np.linalg.norm(local[:, :2], axis=1) - g.size[0], np.abs(local[:, 2]) - g.size[1])
    assert g.type[0] == mujoco.mjtGeom.mjGEOM_MESH, g.name
    k = model.geom_dataid[g.id]
    hull = ConvexHull(model.mesh_vert[model.mesh_vertadr[k]:model.mesh_vertadr[k] + model.mesh_vertnum[k]])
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


def test_every_proxy_collides_but_by_design_checked_for_this_motion_space(mjcf_path, model, motion_space_json):
    """No declared pairs: every proxy and the plate cylinder collide (bit DYN); excluded only a crank and
    its drive (the bore), each mount and the plate, every two mounts (welded rigid to it)."""
    texts = {t.get("name"): t.get("data") for t in ET.parse(mjcf_path).iter("text")}
    assert texts.get("contacts") == motion_space_json["signature"], \
        "stewart.xml's contacts are not checked for motion_space.json: run `npm run space`"
    assert model.npair == 0
    px = [i for i in range(model.ngeom) if model.geom(i).name.startswith("px_")] + [model.geom("plate").id]
    assert all(model.geom_contype[g] & DYN and model.geom_conaffinity[g] & DYN for g in px)
    assert model.geom("plate").contype[0] & 1 and model.geom("plate").conaffinity[0] & 1  # the ball's contact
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
    with pytest.raises(RuntimeError, match=r"no proxy px_crank_hub0, px_crank_hub1, px_crank_hub2, px_crank_hub3, px_crank_hub4, px_crank_hub5: run `npm run assets`"):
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
                    assert px and np.min([outside(model, g, (world - tb) @ Rb) for g in px], axis=0).max() \
                        <= TOL_MM * MM, (i, names[pid])


def test_pairs_stay_apart_where_the_motion_space_reaches(model, rig_json, motion_space_json):
    """Zero, home and every pose the motion space certified (the extents among
    them): no declared pair is in contact (a pair acts within its margin), so
    commanded motion never meets the proxies. The upper gimbal's included:
    its proxies turn with their own joints (one per half: a hull of both
    halves filled the space a neighbour's yoke passes through)."""
    poses = [[0.0] * 6, motion_space_json["home"]["pose"]] + [c["pose"] for c in motion_space_json["certified"]]
    d = mujoco.MjData(model)
    for pose, at in zip(poses, place(poses)):
        assert at["ok"], pose
        _set(model, d, rig_json, at)
        names = [(model.geom(d.contact[c].geom1).name, model.geom(d.contact[c].geom2).name, d.contact[c].dist / MM)
                 for c in range(d.ncon)]
        assert not [n for n in names if n[0].startswith("px_") or n[1].startswith("px_")], (pose, names)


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
    return {k: (*v, walker.run(r, MEET, enforced(plant.m))[0]) for (k, v), r in zip(out.items(), runs)}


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


# The user's drags on the page (host/kinds.py, 60 N): the first passed leg 4's rod and end plate through leg 5's
# crank hub and motor block while the contacts were the surveyed pairs ("their proxies never collide";
# docs/process/385-legs-crossed-overview.jpg); every one of them passed two legs through each other then
USER_DRAGS = [((18.5, -101.5), (0.75, 0.66)), ((14.1, -50.3), (0.994, -0.107)), ((-40.8, 1.2), (-0.96, 0.28)),
              ((28.8, 5.3), (0.78, 0.63)), ((-34.5, -64.2), (-0.28, 0.96))]


@pytest.mark.parametrize("point, toward", USER_DRAGS)
def test_dragged_unpowered_no_part_passes_another(mjcf_path, rig_json, catalog_json, point, toward):
    """Dragged 60 N for 3 s, then let go: every two parts the exact-mesh collider finds through each other are
    pressed into colliding proxies, at most SINK_MM in (an OVERHANG pair: its bound; a mesh intersection is no deeper: each proxy contains
    its part), REST_MM where it rests (it need not by 3 s: free shafts, placeholder damping)."""
    u = np.r_[toward, 0.0]
    plant, f = drag(mjcf_path, point, 60.0 * u / np.linalg.norm(u), 3.0, 3.0)
    ids = {e["name"]: e["id"] for e in catalog_json["parts"]}
    body, m = contacts._body(rig_json, ids), plant.m
    handled = [[a, b] for a in ids for b in ids if a < b and covering(a) and covering(b)]
    run = Walker().run(samples(m, rig_json, f), MEET, enforced(m), handled)
    bad, missing = [], {}
    give = judge("drag", {"qpos": f.qpos, "t": f.t, "rest": f.rest}, run, m, mujoco.MjData(m), body, enforced(m),
                 bad, missing)
    assert not bad and not missing, (bad[:8], missing)
    assert len(run) == len(f.poses), (len(run), len(f.poses), run[-1]["hits"])  # (it need not rest: free shafts)
    assert give <= max(SINK_MM, *(b for b, _ in OVERHANG.values())), give


def test_an_overhang_bound_is_one_pair_on_two_legs_and_nothing_else():
    """balance/through.py OVERHANG: the named pair on two different legs gets its bound, in either order; the same leg, another
    pair or a frame part keeps SINK_MM."""
    (a, b), (bound, why) = next(iter(OVERHANG.items()))
    assert bound > SINK_MM and why
    assert sink_mm(f"legs/leg_4/{a}", f"legs/leg_5/{b}") == sink_mm(f"legs/leg_5/{b}", f"legs/leg_4/{a}") == bound
    assert sink_mm(f"legs/leg_4/{a}", f"legs/leg_4/{b}") == SINK_MM
    assert sink_mm(f"legs/leg_4/{a}", "legs/leg_5/mount/core") == SINK_MM
    assert sink_mm("frame/base", f"legs/leg_1/{a}") == SINK_MM
