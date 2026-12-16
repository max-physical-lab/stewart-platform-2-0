"""Digital twin -> MuJoCo model: stewart XML (generated in web/assets/) + meshes/*.stl.

Topology (exactly constrained, no redundant row): every leg is the real
chain world --A--> crank --Rc--> crank_yoke --R1--> rod --Rr--> rod_yoke
--R2--> fork --R3--> mount, and its mount is welded to the plate (a free
body) where it is bolted: one `weld` equality, 6 independent rows (sites
tip<i> on the mount, up<i> on the plate, coincident frames). The upper
gimbal's two small bodies turn on their own joints, so contacts see the
yoke spin about Rr and the fork about R3.

Every body is laid out at home (twin/home.py), so qpos0 closes the loops.
Joint `ref` is the home angle: qpos equals space/legkin.py's q (A = crank angle).
Body frames are the CAD frame carried to home, so meshes stay in CAD
coordinates and joint axes are rig JSON's as they are. Units: m, kg.

Physics placeholders (docs/simulation.md): masses (twin/mass.py), the
actuator (an ideal joint-level position servo at the crank; plant/plant.py
swaps in the fitted SERVO42D and the drive inertia), no joint limits (twin/
constrain.py adds them). Contacts: the plate cylinder (the ball's, and the
moving plate's proxy), and the contact proxies (twin/proxies.py), each with
every other but the pairs twin/proxies.py excludes (evals/contacts.py
verifies the collapses).
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from pathlib import Path

import mujoco
import numpy as np
from build123d import Compound
from OCP.StlAPI import StlAPI_Writer

from core.rig import zero_placement_of

from .glb import mesh
from .home import compose, forward, home_q, inverse
from .mass import MM, combine, solid_props
from .materials import density
from . import proxies
from .proxies import fmt_vec

CHAIN = [("crank", 0), ("crank_yoke", 1), ("rod", 2), ("rod_yoke", 3), ("fork", 4), ("mount", 5)]
TIMESTEP = 5e-4
KP, KV = 30.0, 0.5  # N·m/rad, N·m·s/rad at the crank: placeholder servo
DAMPING = {"A": 0.02, "passive": 1e-4}  # N·m·s/rad, placeholder
WELD_SOLREF = "0.001 1"  # the mount bolted to the plate: rigid, 2 timesteps (0.002: 0.014 mm open at rest)
# its impedance: MuJoCo's default (0.9, 0.95) left the bolt a spring in series with the drives, 31 % of the plate's
# give under a static load at pose 0 (1.44× the drives' alone, 1.31–1.37× at home; near a singular pose 9× the sag:
# docs/impulse-singularity.md §3); at (0.99, 0.999) 3.9 %, the plant step +1.6 % (paired, within noise); (0.999,
# 0.9999) 0.4 % for +7.6 %. a test since removed held the plate's give to the drives'
WELD_SOLIMP = "0.99 0.999 0.001"
HOME_GAP_MM = 1e-6  # loop closure required at qpos0
RENDER = (1280, 960)  # offscreen buffer = camera resolution
I3 = (np.eye(3), np.zeros(3))


def _quat(r) -> str:
    q = np.zeros(4)
    mujoco.mju_mat2Quat(q, np.asarray(r, float).ravel())
    return fmt_vec(q, 1)


def _rgba(hex_color: str, opacity: float) -> str:
    rgb = [int(hex_color[i : i + 2], 16) / 255 for i in (1, 3, 5)]
    return fmt_vec([*rgb, opacity], 1)


def layout(parts, rig: dict) -> dict:
    """Every solid placed in its MJCF body frame: {body: {frame, solids}}.
    A solid entry is (part, source, transform CAD -> body frame); one source
    (a kin body of one leg, the platform, the frame) shares one transform."""
    by_id = {p.id: p for p in parts}
    plate = (np.eye(3), np.asarray(rig["platform"]["center"], float))
    home = (np.asarray(zero_placement_of(rig)["R"]), np.asarray(zero_placement_of(rig)["t"]))
    on_plate = compose(inverse(plate), home)
    bodies = {
        "world": {"frame": I3, "solids": [(by_id[i], "frame", I3) for i in rig["frame"]]},
        "plate": {"frame": plate, "solids": [(by_id[i], "platform", on_plate) for i in rig["platform"]["ids"]]},
    }
    for g in rig["legs"]:
        i, q = g["index"], home_q(g)
        x = forward(g, q)
        x[5] = (np.asarray(g["mount"]["R"]), np.asarray(g["mount"]["t"]))  # exact
        for b, k in CHAIN:
            bodies[f"{b}{i}"] = {"frame": x[k], "solids": [], "q": q}
        for k, kin in enumerate(rig["bodies"]):
            rel = compose(inverse(bodies[f"{kin}{i}"]["frame"]), x[k])
            bodies[f"{kin}{i}"]["solids"] += [(by_id[pid], kin, rel) for pid in g["bodies"][kin]]
    return bodies


def inertial(body: dict, catalog: dict) -> dict:
    """Mass props of a body from its solids, as twin/massmodel.py weighs
    them: the gearbox output wheel and its inserts ride the crank and count.
    The rest of the drive (rotor, pulleys, belts) is not a body here: the
    plant reflects it onto the crank joint (hw/params.py)."""
    items = [
        (*solid_props(p.solid.wrapped), density(catalog["parts"][p.id]["finish"]), rel) for p, _, rel in body["solids"]
    ]
    return combine(items)


def mesh_groups(bodies: dict, catalog: dict) -> dict:
    """{mesh name: (body, rel transform, rgba, [parts])}: one mesh per body,
    source and look, so colors survive and each geom has one placement."""
    finishes = catalog["finishes"]
    out = {}
    for name, b in bodies.items():
        groups: dict[tuple, list] = {}
        for p, src, rel in b["solids"]:
            e = catalog["parts"][p.id]
            groups.setdefault((src, e["color"], e["finish"]), []).append((p, rel))
        count: dict[str, int] = {}
        for (src, color, fin), items in sorted(groups.items()):
            n = count[src] = count.get(src, -1) + 1
            rgba = _rgba(color, finishes[fin].get("opacity", 1.0))
            out[f"{name}-{src}-{n}"] = (name, items[0][1], rgba, [p for p, _ in items])
    return out


def plate_collider(parts, catalog: dict, rig: dict, pad: float = 0.0) -> dict:
    """The moving plate as a cylinder (pos in the plate frame, size), m."""
    pid = next(i for i in rig["platform"]["ids"] if catalog["parts"][i]["name"] == "platform/moving_plate")
    if not np.allclose(zero_placement_of(rig)["R"], np.eye(3)):
        raise ValueError("plate collider assumes a level home plate")
    bb = next(p for p in parts if p.id == pid).solid.bounding_box()
    lo = np.array([bb.min.X, bb.min.Y, bb.min.Z]) + zero_placement_of(rig)["t"]
    hi = np.array([bb.max.X, bb.max.Y, bb.max.Z]) + zero_placement_of(rig)["t"]
    r = (hi - lo)[:2] / 2
    if abs(r[0] - r[1]) > 0.5:
        raise ValueError(f"moving plate is not a disk: bbox half-extents {r}")
    # grown by `pad` on the rim and the underside only: the top face is the ball's contact and stays the real one
    lo = lo - np.array([0.0, 0.0, pad])
    return {"pos": (lo + hi) / 2 - rig["platform"]["center"], "size": [r.mean() + pad, (hi - lo)[2] / 2]}


def _el(parent, tag: str, **attrs) -> ET.Element:
    return ET.SubElement(parent, tag, {k: str(v) for k, v in attrs.items()})


def _inertial(el, props: dict) -> None:
    i = props["inertia"]
    _el(
        el,
        "inertial",
        pos=fmt_vec(props["pos"], 1),
        mass=f"{props['mass']:.9g}",
        fullinertia=fmt_vec([i[0, 0], i[1, 1], i[2, 2], i[0, 1], i[0, 2], i[1, 2]], 1),
    )


def _geoms(el, body: str, meshes: dict) -> None:
    for name, (b, rel, rgba, _) in meshes.items():
        if b == body:
            _el(
                el,
                "geom",
                type="mesh",
                mesh=name,
                pos=fmt_vec(rel[1]),
                quat=_quat(rel[0]),
                rgba=rgba,
                **{"class": "visual"},
            )


def to_xml(parts, catalog: dict, rig: dict) -> tuple[str, dict]:
    """(MJCF text, mesh groups to export as meshes/<name>.stl)."""
    bodies = layout(parts, rig)
    meshes = mesh_groups(bodies, catalog)
    px = proxies.build(bodies, catalog, rig)
    root = ET.Element("mujoco", model="stewart-platform-2.0")
    _el(root, "compiler", angle="radian", meshdir="meshes", inertiafromgeom="false")
    _el(root, "option", timestep=TIMESTEP, integrator="implicitfast")
    vis = _el(root, "visual")
    _el(vis, "global", offwidth=RENDER[0], offheight=RENDER[1])
    _el(vis, "headlight", ambient="0.4 0.4 0.4", diffuse="0.5 0.5 0.5")
    dflt = _el(root, "default")
    _el(dflt, "geom", contype=0, conaffinity=0)
    _el(_el(dflt, "default", **{"class": "visual"}), "geom", group=2)
    asset = _el(root, "asset")
    for name in meshes:
        _el(asset, "mesh", name=name, file=f"{name}.stl", scale=fmt_vec([1, 1, 1]))
    proxies.assets(asset, px)
    world = _el(root, "worldbody")
    _el(world, "light", pos="0 0 1.5", dir="0 0 -1", directional="true")
    cam = rig["camera"]
    _el(
        world,
        "camera",
        name="eye",
        pos=fmt_vec(cam["position"]),
        xyaxes=fmt_vec([*cam["right"], *cam["up"]], 1),
        fovy=f"{cam['fov_v_deg']:.9g}",
    )
    _geoms(world, "world", meshes)
    proxies.geoms(world, "world", px)
    eq, act = _el(root, "equality"), _el(root, "actuator")
    for g in rig["legs"]:
        i, parent, prev = g["index"], world, I3
        for b, k in CHAIN:
            body = bodies[f"{b}{i}"]
            rel = compose(inverse(prev), body["frame"])
            parent = _el(parent, "body", name=f"{b}{i}", pos=fmt_vec(rel[1]), quat=_quat(rel[0]))
            j = g["joints"][k]
            _el(
                parent,
                "joint",
                name=f"{j['name']}{i}",
                type="hinge",
                pos=fmt_vec(j["point"]),
                axis=fmt_vec(j["dir"], 1),
                ref=f"{body['q'][k]:.12g}",
                damping=DAMPING["A" if k == 0 else "passive"],
            )
            _inertial(parent, inertial(body, catalog))
            _geoms(parent, f"{b}{i}", meshes)
            proxies.geoms(parent, f"{b}{i}", px)
            prev = body["frame"]
        _el(parent, "site", name=f"tip{i}", pos=fmt_vec(g["upper"]))  # the mount frame's axes, at the gimbal center
        _el(eq, "weld", name=f"bolt{i}", site1=f"tip{i}", site2=f"up{i}", solref=WELD_SOLREF, solimp=WELD_SOLIMP)
        _el(act, "position", name=f"crank{i}", joint=f"A{i}", kp=KP, kv=KV)
    plate = bodies["plate"]
    pel = _el(world, "body", name="plate", pos=fmt_vec(plate["frame"][1]))
    _el(pel, "freejoint", name="plate")
    _inertial(pel, inertial(plate, catalog))
    col = plate_collider(parts, catalog, rig)  # the exact disk: the ball's contact (plant/ballworld.py), ball bit only
    _el(
        pel,
        "geom",
        name="plate",
        type="cylinder",
        pos=fmt_vec(col["pos"]),
        size=fmt_vec(col["size"]),
        contype=1,
        conaffinity=1,
        group=3,
        rgba="0.5 0.5 0.5 0.2",
        **proxies.CONTACT,
    )
    # the legs' contact: the disk grown by PAD + TOL on the rim and the underside, as every proxy is grown
    legs = plate_collider(parts, catalog, rig, pad=proxies.PAD + proxies.TOL)
    _el(
        pel,
        "geom",
        name="plate.legs",
        type="cylinder",
        pos=fmt_vec(legs["pos"]),
        size=fmt_vec(legs["size"]),
        contype=proxies.DYN,
        conaffinity=proxies.DYN,
        group=3,
        rgba="0.5 0.5 0.5 0.2",
        **proxies.CONTACT,
    )
    _geoms(pel, "plate", meshes)
    proxies.geoms(pel, "plate", px)
    center = np.asarray(rig["platform"]["center"], float)
    for g in rig["legs"]:
        R = np.asarray(g["mount"]["R"])
        _el(pel, "site", name=f"up{g['index']}", pos=fmt_vec(R @ g["upper"] + g["mount"]["t"] - center), quat=_quat(R))
    proxies.excludes(root, [g["index"] for g in rig["legs"]], px)
    ET.indent(root)
    return ET.tostring(root, encoding="unicode"), meshes


def export_meshes(meshes: dict, out: Path) -> None:
    """meshes/<name>.stl in CAD coordinates (mm; the MJCF scales them)."""
    out.mkdir(parents=True)
    writer = StlAPI_Writer()
    writer.ASCIIMode = False
    for name, (_, _, _, items) in meshes.items():
        mesh(items)
        if not writer.Write(Compound([p.solid for p in items]).wrapped, str(out / f"{name}.stl")):
            raise RuntimeError(f"STL export failed: {name}")


def check(xml_path: Path) -> mujoco.MjModel:
    """Compile and require every loop closed at qpos0 (bodies laid out at home):
    each weld's two site frames coincide."""
    m = mujoco.MjModel.from_xml_path(str(xml_path))
    d = mujoco.MjData(m)
    mujoco.mj_forward(m, d)
    gap = max(np.linalg.norm(d.site(f"tip{i}").xpos - d.site(f"up{i}").xpos) for i in range(m.neq)) / MM
    turn = max(np.linalg.norm(d.site(f"tip{i}").xmat - d.site(f"up{i}").xmat) for i in range(m.neq))
    if gap > HOME_GAP_MM or turn > HOME_GAP_MM * 1e-3:  # rad ≈ mm over a metre
        raise ValueError(f"MJCF home pose leaves a leg loop open: {gap:.2e} mm, {turn:.2e} rad")
    return m
