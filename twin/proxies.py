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
writes them). Every proxy is grown by PAD, the tessellation's chord error
(the true surface may bulge that far past the vertices), so it stays
conservative of the true surface; a pair then acts at contact (margin 0:
MJX implements no margin between meshes) where the bare hulls are 2 PAD apart.

A rule covers parts by name within each leg (catalog `legs/leg_<i>/<rest>`,
RULES) or in the frame (FRAME):
- hull: the convex hull of the part's own vertices grown by PAD, as a few
  planes supporting it (twin/outer.py, within Rule.tol of the grown hull;
  an inline MJCF mesh in its body's frame), the tightest convex shape
  containing it. Oriented boxes met the motor block 4.0 mm early at the
  motion space's pitch extremes, where the meshes just touch.
- capsule on a joint axis: the least radius, then the shortest segment
  keeping every vertex within it, its radius grown by PAD (a part coaxial
  with the joint: the rod).
- slab: a non-convex extrusion (a plate, an L-bent wall) as convex prisms
  (twin/slab.py), each grown as a hull, one geom each, `<name>.<k>`.
A hull may be split into slabs along its long axis (Rule.split), each
grown on its own, `<name>.<k>`: MuJoCo tests a declared pair's bounding
spheres before its shapes, and a large part's sphere holds its neighbours
at every pose; balance/contacts.py then pairs only the pieces that meet.
A hull with a joint (Rule.axis) is cut at its steps instead: every plane of
its own faces normal to that joint's axis (`_steps`), where a stepped
part's hull would fill the corner a neighbour passes through.

Units: mm in the fits, m in the MJCF.
"""

from __future__ import annotations

import xml.etree.ElementTree as ET
from fnmatch import fnmatchcase
from typing import NamedTuple

import numpy as np
from OCP.BRep import BRep_Tool
from OCP.TopAbs import TopAbs_FACE
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS

from .glb import CHORD, mesh
from .home import compose, forward, home_q, inverse
from .outer import outer
from .slab import prisms

PAD = CHORD  # mm: how far the true surface may bulge past the tessellation's vertices
TOL = CHORD  # mm: how far a grown hull's few planes may overstep it (twin/outer.py)
MM = 1e-3


class Rule(NamedTuple):
    parts: list  # part names (within a leg for RULES)
    shape: str  # hull, capsule or slab
    axis: str | None = None  # a capsule's joint; a hull's: cut at its steps normal to it (`_steps`)
    tol: float = TOL  # mm, a hull's (twin/outer.py)
    split: int = 1  # a hull as this many pieces, slabs along its long axis (`_split`)


# role -> Rule. The gimbal's yoke and fork are bodies of their own
# (twin/mjcf.py), so their hulls turn with them: a shape fixed to the rod
# around the yoke would have to be its solid of revolution about Rr, which
# met the neighbouring yoke 4.8 mm early at home. Each half is a hull of its
# own: one hull of both fills the space between them, where the next leg's
# yoke passes (0.01 mm into it at a motion-space pose whose meshes are
# 1.90 mm apart; one per half: 1.65 mm).
RULES = {
    "motor_block": Rule(["drive/motor_block"], "hull"),
    "crank_hub": Rule(["crank/hub"], "hull"),  # meets a rod's end plate at the machine's roll −36° extreme
    "gear_output": Rule(["drive/gearbox/output"], "hull"),  # meets the next leg's rod end plates past a power cut
    "crank_yoke_a": Rule(["crank_yoke/clamp_a"], "hull"),
    "crank_yoke_b": Rule(["crank_yoke/clamp_b"], "hull"),
    "rod": Rule(["rod/rod"], "capsule", "Rr"),
    "end_plate_a": Rule(["rod/end_plate_a"], "hull"),
    "end_plate_b": Rule(["rod/end_plate_b"], "hull"),
    # each half an L along the rod: a wide base, a narrower prong; one hull
    # filled the step, where its own mount's flange passes (0.004 mm off the
    # hull at the SEARCH 7 space's pitch extreme, the meshes 0.345 mm apart)
    "rod_yoke_a": Rule(["rod_yoke/clamp_a"], "hull", "Rr"),
    "rod_yoke_b": Rule(["rod_yoke/clamp_b"], "hull", "Rr"),
    "fork_a": Rule(["fork/half_a"], "hull"),
    "fork_b": Rule(["fork/half_b"], "hull"),
    "mount_lower": Rule(["mount/plate_lower"], "hull"),  # the yoke's clamps reach its underside
}
# role -> Rule; a part matched by a `*` pattern gets a proxy of its own,
# named after it (frame/walls/wall_0: px_wall_0)
FRAME = {"top_plate": Rule(["frame/top_plate"], "slab"), "cover": Rule(["frame/cover"], "hull"),
         "wall": Rule(["frame/walls/*"], "slab")}
# every declared pair: as stiff as the R1 stop (twin/constrain.py LIMIT_SOLREF,
# MuJoCo's default solimp); μ ASSUMED (printed PLA on PLA and aluminium)
PAIR = {"condim": "3", "margin": "0", "solref": "0.002 1", "solimp": "0.9 0.95 0.001",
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
        return next((name(role, int(leg)) for role, rule in RULES.items() if rest in rule.parts), None)
    for role, rule in FRAME.items():
        for pat in rule.parts:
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


def _split(pts: np.ndarray, faces: np.ndarray, k: int) -> list[np.ndarray]:
    """A closed mesh as k slabs of equal length along its long (principal) axis (`_slabs`)."""
    ax = np.linalg.svd(pts - pts.mean(axis=0), full_matrices=False)[2][0]
    t = pts @ ax
    return _slabs(pts, faces, ax, np.linspace(t.min(), t.max(), k + 1)[1:-1])


STEP_COS = 0.9999  # a face normal to the axis: within 0.8°
STEP_GAP = 0.05  # mm: a step this close to an end is the end


def _steps(pts: np.ndarray, faces: np.ndarray, w) -> list[np.ndarray]:
    """A closed mesh cut at its steps along w: every plane its own planar faces
    normal to w lie in, between its ends (`_slabs`)."""
    w = np.asarray(w, float) / np.linalg.norm(w)
    tri = pts[faces]
    n = np.cross(tri[:, 1] - tri[:, 0], tri[:, 2] - tri[:, 0])
    a = np.linalg.norm(n, axis=1)
    level = tri.mean(axis=1) @ w
    normal = (a > 0) & (np.abs(n @ w) > STEP_COS * a)
    t = pts @ w
    inner = np.unique(np.round(level[normal & (level > t.min() + STEP_GAP) & (level < t.max() - STEP_GAP)], 3))
    return _slabs(pts, faces, w, inner)


def _slabs(pts: np.ndarray, faces: np.ndarray, ax, inner) -> list[np.ndarray]:
    """A closed mesh as point sets, slabs along ax between its ends and the
    planes at `inner` (ascending), each slab's hull containing the part
    within it: its edges clipped to the slab's open interval (a face lying
    in a cut plane goes with the side its edges run into: a step's face is
    the slab below's, so the slab above does not fill the step's corner)."""
    t = pts @ ax
    cuts = [t.min(), *inner, t.max()]
    e = np.unique(np.sort(np.vstack([faces[:, [0, 1]], faces[:, [1, 2]], faces[:, [2, 0]]]), axis=1), axis=0)
    e = np.where((t[e[:, 0]] <= t[e[:, 1]])[:, None], e, e[:, ::-1])  # ta <= tb
    ta, tb, A, B = t[e[:, 0]], t[e[:, 1]], pts[e[:, 0]], pts[e[:, 1]]
    span = np.where(tb > ta, tb - ta, 1.0)
    out = []
    for lo, hi in zip(cuts[:-1], cuts[1:]):
        m = (ta < hi) & (tb > lo)
        at = lambda h: A[m] + ((h - ta[m]) / span[m])[:, None] * (B[m] - A[m])  # noqa: E731
        out.append(np.vstack([at(np.maximum(ta[m], lo)), at(np.minimum(tb[m], hi))]))
    return out


def _axis(g: dict, joint: str, frame) -> tuple[np.ndarray, np.ndarray, int]:
    """(point mm, unit direction, index) of a leg's joint axis at pose 0, in
    an MJCF body's frame (CAD -> world at pose 0); the axis rides kin body k."""
    k = next(k for k, j in enumerate(g["joints"]) if j["name"] == joint)
    R, t = compose(inverse(frame), forward(g, home_q(g))[k])
    w = R @ g["joints"][k]["dir"]
    return R @ g["joints"][k]["point"] + t, w / np.linalg.norm(w), k


def build(bodies: dict, catalog: dict, rig: dict, mesh_of=tessellation) -> dict:
    """{geom name: proxy} for every rule (in every leg): {body, parts (ids),
    type, and verts (hull) or ends/radius/axis (capsule)} in its MJCF body's
    frame (twin/mjcf.layout), mm. A slab is hulls named `<name>.<k>`."""
    names = {pid: e["name"] for pid, e in catalog["parts"].items()}
    where = {p.id: (body, p, rel) for body, b in bodies.items() for p, _, rel in b["solids"]}
    jobs = [(name(role, g["index"]), g, rule, [f"legs/leg_{g['index']}/{w}" for w in rule.parts])
            for g in rig["legs"] for role, rule in RULES.items()]
    for role, rule in FRAME.items():
        each = [n for n in names.values() for pat in rule.parts if "*" in pat and fnmatchcase(n, pat)]
        jobs += [(covering(n), None, rule, [n]) for n in sorted(each)] or [(f"px_{role}", None, rule, rule.parts)]
    out = {}
    for nm, g, rule, wanted in jobs:
        ids = [pid for pid in where if names[pid] in wanted]
        if len(ids) != len(wanted):
            raise ValueError(f"proxy {nm}: want {wanted}, found {[names[p] for p in ids]}")
        body = {where[pid][0] for pid in ids}
        if len(body) != 1:
            raise ValueError(f"proxy {nm} spans bodies {sorted(body)}")
        body = body.pop()
        meshes = [mesh_of(where[pid][1]) for pid in ids]
        pts = np.vstack([V @ where[pid][2][0].T + where[pid][2][1] for pid, (V, _) in zip(ids, meshes)])
        faces = np.vstack([F + sum(len(V) for V, _ in meshes[:k]) for k, (_, F) in enumerate(meshes)])
        px = {"body": body, "parts": ids, "type": "capsule" if rule.shape == "capsule" else "hull"}
        if rule.shape == "slab" or rule.split > 1 or (rule.shape == "hull" and rule.axis):
            cut = prisms(pts, faces) if rule.shape == "slab" else _split(pts, faces, rule.split) \
                if rule.split > 1 else _steps(pts, faces, _axis(g, rule.axis, bodies[body]["frame"])[1])
            out |= {f"{nm}.{k}": {**px, "verts": outer(piece, PAD, rule.tol)} for k, piece in enumerate(cut)}
            continue
        if rule.shape == "hull":
            px["verts"] = outer(pts, PAD, rule.tol)
        else:
            p, w, _ = _axis(g, rule.axis, bodies[body]["frame"])
            a, b, r = fit_capsule(pts, p, w)
            px.update(axis=(p, w), ends=(a, b), radius=r + PAD)
        out[nm] = px
    return out


def _f(v, k: float = MM) -> str:
    return " ".join(f"{x * k:.12g}" for x in np.ravel(v))


def assets(asset: ET.Element, proxies: dict) -> None:
    """Each hull as an inline mesh (vertices only: MuJoCo takes their hull)."""
    for nm, px in proxies.items():
        if px["type"] == "hull":
            ET.SubElement(asset, "mesh", name=nm, vertex=_f(px["verts"]))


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
