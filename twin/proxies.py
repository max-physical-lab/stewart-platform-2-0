"""Contact proxies: convex shapes that contain parts, for MuJoCo contacts.

MuJoCo collides a mesh geom by its convex hull, so the visual meshes (one
per body and look, twin/mjcf.mesh_groups) would fill every gap between
parts; a proxy is instead one convex shape around one part (or a few that
stay convex together), fitted to the part's tessellated vertices, so it
never lets the part through, at the price of meeting early where the part
is not convex. Proxies are geoms of their MJCF body with no contacts of
their own (contype = conaffinity = 0, group 3): a collision exists only as
a declared <contact><pair> between proxies whose meshes do meet
(balance/contacts.py decides which by releasing the plant; `declare`
writes them). Each pair acts at `margin` = 2 PAD: the tessellation's chord
error on both sides, so the shapes stay conservative of the true surfaces.

A rule covers parts by name within each leg (catalog `legs/leg_<i>/<rest>`,
RULES) or in the frame (FRAME):
- hull: the convex hull of the part's own vertices (an inline MJCF mesh in
  its body's frame, MuJoCo colliding it by that hull), the tightest convex
  shape containing it. Oriented boxes met the motor block 4.0 mm early at
  the motion space's pitch extremes, where the meshes just touch.
- capsule on a joint axis: the least radius, then the shortest segment
  keeping every vertex within it (a part coaxial with the joint: the rod).
- rider: parts lumped into a body across a joint (twin/mjcf.py LUMP:
  rod_yoke rides the rod, off it by the Rr angle, which turns through
  ±180° across the reachable poses) turn about that axis relative to the
  body; any shape fixed to it is their solid of revolution, which met the
  neighbouring yoke 4.8 mm early at home and overlapped it by 2.9 mm at the
  motion space's yaw extremes. A rider is instead the hull of the parts and
  their half-turn, re-posed at every step from where the two bodies are
  (balance/riders.py): R2 is ⊥ Rr and ⊥ R3 (fixed in the plate), so the
  yoke's turn is that of rod axis × R3 axis. The fork, lumped into the
  plate, turns about R3 the same way. `custom` writes each rider's axes as
  an MJCF numeric.
- slab: a non-convex extrusion (a plate, an L-bent wall) as convex prisms
  (twin/slab.py), one geom each, `<name>.<k>`.

Units: mm in the fits, m in the MJCF.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from fnmatch import fnmatchcase

import numpy as np
from OCP.BRep import BRep_Tool
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS
from scipy.spatial import ConvexHull

from .glb import CHORD, mesh
from .home import compose, forward, home_q, inverse
from .slab import prisms

PAD = CHORD  # mm: how far the true surface may bulge past the tessellation's vertices
MM = 1e-3
# role -> (part names within a leg, shape, axis joint for a capsule; for a
# rider, its joint and the joint fixing the other axis)
RULES = {
    "motor_block": (["drive/motor_block"], "hull", None),
    "crank_hub": (["crank/hub"], "hull", None),  # meets a rod's end plate at the machine's roll −36° extreme
    "gear_output": (["drive/gearbox/output"], "hull", None),  # meets the next leg's rod end plates past a power cut
    "crank_yoke_a": (["crank_yoke/clamp_a"], "hull", None),
    "crank_yoke_b": (["crank_yoke/clamp_b"], "hull", None),
    "rod": (["rod/rod"], "capsule", "Rr"),
    "end_plate_a": (["rod/end_plate_a"], "hull", None),
    "end_plate_b": (["rod/end_plate_b"], "hull", None),
    "rod_yoke": (["rod_yoke/clamp_a", "rod_yoke/clamp_b"], "rider", ("Rr", "R3")),
    "fork": (["fork/half_a", "fork/half_b"], "rider", ("R3", "Rr")),  # on the plate, turning about R3
    "mount_lower": (["mount/plate_lower"], "hull", None),  # on the plate: the yoke's clamps reach its underside
}
# role -> (part names, shape, axis); a part matched by a `*` pattern gets a
# proxy of its own, named after it (frame/walls/wall_0: px_wall_0)
FRAME = {"top_plate": (["frame/top_plate"], "slab", None), "cover": (["frame/cover"], "hull", None),
         "wall": (["frame/walls/*"], "slab", None)}
# every declared pair: as stiff as the R1 stop (twin/constrain.py LIMIT_SOLREF,
# MuJoCo's default solimp); μ ASSUMED (printed PLA on PLA and aluminium)
PAIR = {"condim": "3", "margin": f"{2 * PAD * MM:.12g}", "solref": "0.002 1", "solimp": "0.9 0.95 0.001",
        "friction": "0.3 0.3 0.005 0.0001 0.0001"}
RGBA = "1 0.4 0.1 0.3"


def name(role: str, leg: int) -> str:
    return f"px_{role}{leg}"


def covering(part: str) -> str | None:
    """The proxy covering a part (catalog name), or None: a geom's name, or
    for a slab its geoms' stem (`pieces`). The moving plate's is the plate
    cylinder (twin/mjcf.plate_collider: its bounding disk), the ball's contact."""
    if part == "platform/moving_plate":
        return "plate"
    if part.startswith("legs/leg_"):
        leg, rest = part.removeprefix("legs/leg_").split("/", 1)
        return next((name(role, int(leg)) for role, (parts, _, _) in RULES.items() if rest in parts), None)
    for role, (parts, _, _) in FRAME.items():
        for pat in parts:
            if fnmatchcase(part, pat):
                return f"px_{part.rsplit('/', 1)[1]}" if "*" in pat else f"px_{role}"
    return None


def pieces(stem: str, geoms) -> list[str]:
    """The geoms a proxy name stands for, among `geoms` (names)."""
    return [g for g in geoms if g == stem or g.startswith(f"{stem}.")]


def tessellation(part) -> tuple[np.ndarray, np.ndarray]:
    """(vertices CAD mm, triangles) of the part as twin/glb.mesh left it (the GLB's)."""
    mesh([part])
    pts, tris = [], []
    ex = TopExp_Explorer(part.solid.wrapped, TopAbs_FACE)
    while ex.More():
        loc = TopLoc_Location()
        tri = BRep_Tool.Triangulation_s(TopoDS.Face(ex.Current()), loc)
        if tri is not None:
            tr, base = loc.Transformation(), len(pts)
            pts += [tri.Node(k).Transformed(tr).Coord() for k in range(1, tri.NbNodes() + 1)]
            tris += [[base + n - 1 for n in tri.Triangle(k).Get()] for k in range(1, tri.NbTriangles() + 1)]
        ex.Next()
    if not pts:
        raise ValueError(f"part {part.id} has no triangulation")
    return np.array(pts), np.array(tris, int)


def fit_capsule(points: np.ndarray, p, w) -> tuple[np.ndarray, np.ndarray, float]:
    """(end, end, radius) of the least capsule on the line through p along w."""
    p, w = np.asarray(p, float), np.asarray(w, float) / np.linalg.norm(w)
    rel = points - p
    t = rel @ w
    r = np.linalg.norm(rel - np.outer(t, w), axis=1)
    radius = r.max()
    h = np.sqrt(radius ** 2 - r ** 2)
    t0, t1 = (t + h).min(), (t - h).max()
    if t0 > t1:  # short enough for a sphere
        t0 = t1 = (t0 + t1) / 2
    return p + t0 * w, p + t1 * w, float(radius)


def _axis(g: dict, joint: str, frame) -> tuple[np.ndarray, np.ndarray, int]:
    """(point mm, unit direction, index) of a leg's joint axis at pose 0, in
    an MJCF body's frame (CAD -> world at pose 0); the axis rides kin body k."""
    k = next(k for k, j in enumerate(g["joints"]) if j["name"] == joint)
    R, t = compose(inverse(frame), forward(g, home_q(g))[k])
    w = R @ g["joints"][k]["dir"]
    return R @ g["joints"][k]["point"] + t, w / np.linalg.norm(w), k


def build(bodies: dict, catalog: dict, rig: dict, mesh_of=tessellation) -> dict:
    """{geom name: proxy} for every rule (in every leg): {body, parts (ids),
    type, and verts (hull) or ends/radius/axis (capsule); a rider its axis and rider: (other axis, other body)} in its MJCF body's
    frame (twin/mjcf.layout), mm. A slab is hulls named `<name>.<k>`."""
    names = {pid: e["name"] for pid, e in catalog["parts"].items()}
    where = {p.id: (body, p, rel) for body, b in bodies.items() for p, _, rel in b["solids"]}
    jobs = [(name(role, g["index"]), g, rule, [f"legs/leg_{g['index']}/{w}" for w in rule[0]])
            for g in rig["legs"] for role, rule in RULES.items()]
    for role, rule in FRAME.items():
        each = [n for n in names.values() for pat in rule[0] if "*" in pat and fnmatchcase(n, pat)]
        jobs += [(covering(n), None, rule, [n]) for n in sorted(each)] or [(f"px_{role}", None, rule, rule[0])]
    out = {}
    for nm, g, (_, shape, axis), wanted in jobs:
        ids = [pid for pid in where if names[pid] in wanted]
        if len(ids) != len(wanted):
            raise ValueError(f"proxy {nm}: want {wanted}, found {[names[p] for p in ids]}")
        body = {where[pid][0] for pid in ids}
        if len(body) != 1:
            raise ValueError(f"proxy {nm} spans bodies {sorted(body)}")
        body = body.pop()
        meshes = [mesh_of(where[pid][1]) for pid in ids]
        pts = np.vstack([V @ where[pid][2][0].T + where[pid][2][1] for pid, (V, _) in zip(ids, meshes)])
        px = {"body": body, "parts": ids, "type": "capsule" if shape == "capsule" else "hull"}
        if shape == "slab":
            faces = np.vstack([F + sum(len(V) for V, _ in meshes[:k]) for k, (_, F) in enumerate(meshes)])
            out |= {f"{nm}.{k}": {**px, "verts": prism} for k, prism in enumerate(prisms(pts, faces))}
            continue
        if shape == "hull":
            px["verts"] = pts[ConvexHull(pts).vertices]
        else:
            p, w, _ = _axis(g, axis if shape == "capsule" else axis[0], bodies[body]["frame"])
            px["axis"] = (p, w)
            if shape == "rider":
                k = next(k for k, j in enumerate(g["joints"]) if j["name"] == axis[1])
                other = where[g["bodies"][rig["bodies"][k]][0]][0]  # the MJCF body the other axis is fixed in
                _, e, _ = _axis(g, axis[1], bodies[other]["frame"])
                half = p + (pts - p) @ (2 * np.outer(w, w) - np.eye(3)).T  # turned 180° about the axis
                both = np.vstack([pts, half])
                px.update(verts=both[ConvexHull(both).vertices], rider=(e, other))
            else:
                a, b, r = fit_capsule(pts, p, w)
                px.update(ends=(a, b), radius=r)
        out[nm] = px
    return out


def _f(v, k: float = MM) -> str:
    return " ".join(f"{x * k:.12g}" for x in np.ravel(v))


def assets(asset: ET.Element, proxies: dict) -> None:
    """Each hull as an inline mesh (vertices only: MuJoCo takes their hull)."""
    for nm, px in proxies.items():
        if px["type"] == "hull":
            ET.SubElement(asset, "mesh", name=nm, vertex=_f(px["verts"]))


def custom(root: ET.Element, proxies: dict) -> None:
    """Each rider's axes for balance/riders.py: <numeric name="rider:<geom>:
    <other body>" data="p (m) w e">."""
    el = root.find("custom")
    if el is None:
        el = ET.SubElement(root, "custom")
    for nm, px in proxies.items():
        if "rider" in px:
            e, other = px["rider"]
            ET.SubElement(el, "numeric", name=f"rider:{nm}:{other}",
                          data=" ".join([_f(px["axis"][0]), _f(px["axis"][1], 1), _f(e, 1)]))


def geoms(parent: ET.Element, body: str, proxies: dict) -> None:
    """The proxies of `body` as geoms of `parent` (no contacts unless paired)."""
    for nm, px in proxies.items():
        if px["body"] != body:
            continue
        common = {"name": nm, "contype": "0", "conaffinity": "0", "group": "3", "rgba": RGBA}
        if px["type"] == "hull":
            ET.SubElement(parent, "geom", type="mesh", mesh=nm, **common)
        else:
            ET.SubElement(parent, "geom", type="capsule", fromto=_f(np.concatenate(px["ends"])),
                          size=_f([px["radius"]]), **common)


def declare(xml: str, pairs) -> str:
    """MJCF text with exactly these proxy pairs as <contact><pair> (idempotent)."""
    root = ET.fromstring(xml)
    for c in root.findall("contact"):
        root.remove(c)
    if pairs:
        contact = ET.SubElement(root, "contact")
        for a, b in sorted({tuple(sorted(p)) for p in pairs}):
            ET.SubElement(contact, "pair", geom1=a, geom2=b, **PAIR)
    ET.indent(root)
    return ET.tostring(root, encoding="unicode")
