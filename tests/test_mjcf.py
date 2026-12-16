"""MuJoCo model (stewart XML (generated in web/assets/)) against space/tracked_platform.py's IK.

Everything is compared with transforms the platform computes, independently of
twin/mjcf.py's layout: body frames, mesh placement, and the closed loops
when the crank servos are driven to the IK's crank angles.
"""

import struct
import xml.etree.ElementTree as ET

import mujoco
import numpy as np
import pytest

POSES = [
    [0, 0, 0, 0, 0, 0],
    [0, 0, 25, 0, 0, 0],
    [0, 0, -18, 0, 0, 0],
    [15, -10, 10, 8, -6, 12],
    [0, 0, 0, 10, 0, 0],
    [0, 0, 0, 0, 0, 20],
    [20, 0, 0, 0, 0, 0],
]
SETTLE_S = 3.0
MM = 1e-3


def T(js) -> tuple[np.ndarray, np.ndarray]:
    return np.array(js["R"]).reshape(3, 3), np.array(js["t"])


def compose(a, b):
    return a[0] @ b[0], a[0] @ b[1] + a[1]


@pytest.fixture(scope="module")
def model(mjcf_path):
    return mujoco.MjModel.from_xml_path(str(mjcf_path))


@pytest.fixture(scope="module")
def ik(platform_ik):
    out = platform_ik(POSES)["solved"]
    assert all(s["ok"] for s in out)
    return out


def settle(m, crank_deg, gravity=True) -> mujoco.MjData:
    d = mujoco.MjData(m)
    saved = m.opt.gravity.copy()
    m.opt.gravity[:] = saved if gravity else 0
    try:
        d.ctrl[:] = np.radians(crank_deg)
        for _ in range(int(SETTLE_S / m.opt.timestep)):
            mujoco.mj_step(m, d)
    finally:
        m.opt.gravity[:] = saved
    return d


def plate_frame(rig, sol):
    """MJCF plate body frame = Tp ∘ (I, platform center), mm."""
    return compose(T(sol["Tp"]), (np.eye(3), np.array(rig["platform"]["center"])))


def body_err(d, name, want) -> tuple[float, float]:
    """(position mm, rotation rad) between a MuJoCo body and a transform (mm)."""
    b = d.body(name)
    r = b.xmat.reshape(3, 3)
    ang = np.linalg.norm(r.T @ want[0] - np.eye(3)) / np.sqrt(2)  # ≈ angle, no arccos loss
    return float(np.linalg.norm(b.xpos / MM - want[1])), float(ang)


def legs_err(d, rig, sol) -> tuple[float, float]:
    """Worst (position mm, rotation rad) of the plate and every leg body
    (the gimbal's yoke and fork included: they turn on their own joints)."""
    errs = [body_err(d, "plate", plate_frame(rig, sol))]
    for i in range(6):
        errs += [body_err(d, f"{b}{i}", T(sol["bodies"][i][k])) for k, b in enumerate(rig["bodies"])]
    return max(e[0] for e in errs), max(e[1] for e in errs)


def weld_gap(d, i) -> tuple[float, float]:
    """(mm, rad) between a leg's mount and its plate socket (the weld's two frames)."""
    a, b = d.site(f"tip{i}"), d.site(f"up{i}")
    r = a.xmat.reshape(3, 3).T @ b.xmat.reshape(3, 3)
    return float(np.linalg.norm(a.xpos - b.xpos) / MM), float(np.linalg.norm(r - np.eye(3)) / np.sqrt(2))


def test_home_layout_matches_web_kin(model, rig_json, ik):
    d = mujoco.MjData(model)
    mujoco.mj_forward(model, d)
    # the platform's own home solution carries ~1e-11 rad of noise (×150 mm arms)
    pos, ang = legs_err(d, rig_json, ik[0])
    assert pos < 1e-7 and ang < 1e-9
    for i, g in enumerate(rig_json["legs"]):  # joint ref: qpos reads the platform's q
        for k, j in enumerate(g["joints"]):
            assert abs(d.joint(f"{j['name']}{i}").qpos[0] - ik[0]["q"][i][k]) < 1e-9
        gap, turn = weld_gap(d, i)
        assert gap < 1e-6 and turn < 1e-9


def _stl(path) -> np.ndarray:
    """Unique vertices of a binary STL in first-occurrence order (MuJoCo's
    order after it merges duplicates)."""
    b = path.read_bytes()
    n = struct.unpack("<I", b[80:84])[0]
    rec = np.frombuffer(b[84 : 84 + 50 * n], dtype=[("n", "<3f4"), ("v", "<9f4"), ("a", "<u2")])
    v = rec["v"].reshape(-1, 3)
    _, first = np.unique(v, axis=0, return_index=True)
    return v[np.sort(first)].astype(float)


def test_every_mesh_where_web_kin_puts_it(model, rig_json, ik, mjcf_path):
    """Home: each geom's vertices (MuJoCo) = its CAD vertices moved by the
    platform transform of its source body (STL vertices are float32)."""
    d = mujoco.MjData(model)
    mujoco.mj_forward(model, d)
    kin = {b: k for k, b in enumerate(rig_json["bodies"])}
    home = ik[0]
    checked = 0
    for g in range(model.ngeom):
        if model.geom_type[g] != mujoco.mjtGeom.mjGEOM_MESH or model.geom(g).name.startswith("px_"):
            continue  # a contact proxy (tests/test_contacts.py)
        mesh = model.mesh(model.geom_dataid[g]).name
        body, src, _ = mesh.split("-")
        if src == "frame":
            want = (np.eye(3), np.zeros(3))
        elif src == "platform":
            want = T(home["plate"])
        else:
            name, leg = (src[:-1], int(src[-1])) if body == "plate" else (src, int(body[-1]))
            want = T(home["bodies"][leg][kin[name]])
        cad = _stl(mjcf_path.parent / "meshes" / f"{mesh}.stl") @ want[0].T + want[1]
        a, n = model.mesh_vertadr[model.geom_dataid[g]], model.mesh_vertnum[model.geom_dataid[g]]
        mj = (d.geom_xpos[g] + model.mesh_vert[a : a + n] @ d.geom_xmat[g].reshape(3, 3).T) / MM
        assert len(cad) == len(mj), mesh
        assert np.abs(cad - mj).max() < 1e-3, mesh  # vertex by vertex
        checked += 1
    assert checked == sum(1 for k in range(model.nmesh) if not model.mesh(k).name.startswith("px_"))


@pytest.mark.parametrize("n", range(len(POSES)))
def test_ik_cranks_close_the_platform_gravity_off(model, rig_json, ik, n):
    """Servos at the platform's crank angles, no gravity: the plate settles on
    the platform's pose (every upper center within 1e-3 mm of Tp·upper)."""
    sol = ik[n]
    d = settle(model, sol["crankDeg"], gravity=False)
    tp = T(sol["Tp"])
    for i, g in enumerate(rig_json["legs"]):
        up = np.array(g["mount"]["R"]) @ g["upper"] + g["mount"]["t"]
        assert np.linalg.norm(d.site(f"up{i}").xpos / MM - (tp[0] @ up + tp[1])) < 1e-3
    pos, ang = legs_err(d, rig_json, sol)
    assert pos < 1e-3 and ang < 1e-6


def test_loops_stay_closed_under_gravity(model, ik):
    sol = ik[3]  # combined pose
    d = settle(model, sol["crankDeg"], gravity=True)
    gaps = [weld_gap(d, i) for i in range(6)]
    assert max(g for g, _ in gaps) < 0.05 and max(t for _, t in gaps) < 1e-3


def test_camera_is_the_rig_camera(model, rig_json):
    d = mujoco.MjData(model)
    mujoco.mj_forward(model, d)
    cam, c = rig_json["camera"], d.camera("eye")
    r = c.xmat.reshape(3, 3)  # columns: right, up, -view
    assert np.allclose(c.xpos / MM, cam["position"], atol=1e-6)
    assert np.allclose(r[:, 0], cam["right"]) and np.allclose(r[:, 1], cam["up"])
    assert np.allclose(-r[:, 2], cam["dir"])
    assert abs(model.cam_fovy[model.camera("eye").id] - cam["fov_v_deg"]) < 1e-6
    assert (model.vis.global_.offwidth, model.vis.global_.offheight) == tuple(cam["resolution"])


def _moving(model) -> list[int]:
    """Bodies that move: the world's static proxy bodies (frame, drive<i>: twin/proxies.py `static`) carry no mass."""
    return [b for b in range(1, model.nbody) if model.body_weldid[b] != 0]


def test_static_bodies_are_only_proxy_holders(model, mjcf_path):
    static = {model.body(b).name for b in range(1, model.nbody) if model.body_weldid[b] == 0}
    assert static == {"frame", *(f"drive{i}" for i in range(6))}
    for el in ET.parse(mjcf_path).iter("body"):
        if el.get("name") in static:
            assert el.find("inertial") is None and all(g.get("name", "").startswith("px_") for g in el.findall("geom"))


def test_inertials_compile_as_written(model, mjcf_path):
    """fullinertia (ixx iyy izz ixy ixz iyz, body frame) -> MuJoCo's principal
    form must give back the same tensor, center of mass and mass."""
    moving = {model.body(b).name for b in _moving(model)}
    for el in ET.parse(mjcf_path).iter("body"):
        if el.get("name") not in moving:
            continue
        inert, b = el.find("inertial"), model.body(el.get("name"))
        assert inert is not None
        xx, yy, zz, xy, xz, yz = map(float, inert.attrib["fullinertia"].split())
        want = np.array([[xx, xy, xz], [xy, yy, yz], [xz, yz, zz]])
        r = np.zeros(9)
        mujoco.mju_quat2Mat(r, b.iquat)
        r = r.reshape(3, 3)
        assert np.allclose(r @ np.diag(b.inertia) @ r.T, want, rtol=1e-6, atol=1e-15)
        assert np.allclose(b.ipos, list(map(float, inert.attrib["pos"].split())))
        assert abs(b.mass[0] - float(inert.attrib["mass"])) < 1e-12


def test_masses_are_physical(model):
    masses = {model.body(b).name: model.body_mass[b] for b in _moving(model)}
    assert all(v > 0 for v in masses.values())
    disk = 227e-6 * 1190  # the acrylic plate alone: 227 cm³ at 1.19 g/cm³, r = 110 mm
    assert masses["plate"] > disk
    plate = model.body("plate")
    assert plate.inertia.max() > disk * 0.11**2 / 2  # Izz of the bare disk
