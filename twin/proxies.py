"""Contact proxies: convex shapes that contain parts, for MuJoCo contacts.

MuJoCo collides a mesh geom by its convex hull, so the visual meshes (one
per body and look, twin/mjcf.mesh_groups) would fill every gap between
parts; a proxy is instead one convex shape around one part (or a few that
stay convex together), fitted to the part's tessellated vertices, so it
never lets the part through, at the price of meeting early where the part
is not convex. Proxies are geoms of their MJCF body (group 3) and collide
with every other (dynamic contacts, bit DYN) but on their own body, its parent
or child, and the body pairs `excludes` names (a crank in its drive's bore,
the bodies welded rigid to the plate); the world's are static bodies of their
own (each leg's drive, the frame). Every pair the machine can bring together
collides, wherever it gets there (pairs declared from surveyed collapses let a
dragged platform pass two legs through each other: docs/pitfalls.md#contact-proxy-dynamic). Each is grown by PAD, the chord
error (the true surface may bulge that far past the vertices): conservative
of the true surface; contacts act at contact (margin 0: MJX has no margin
between meshes) where the bare hulls are 2 PAD apart.

A rule covers parts by name within each leg (catalog `legs/leg_<i>/<rest>`,
RULES) or in the frame (FRAME):
- hull: the convex hull of the part's own vertices grown by PAD, as a few
  planes supporting it (twin/outer.py, within Rule.tol of the grown hull;
  an inline MJCF mesh in its body's frame), the tightest convex shape
  containing it. Oriented boxes met the motor block 4.0 mm early at the
  motion space's pitch extremes, where the meshes just touch.
- slab: a non-convex extrusion (a plate, an L-bent wall) as convex prisms
  (twin/slab.py), each grown as a hull, one geom each, `<name>.<k>`.
A hull may be split into slabs along its long axis (Rule.split, twin/cuts.py), each
grown on its own, `<name>.<k>`: a large part's bounding box holds its
neighbours at every pose (a narrowphase on every step).
A hull with a joint (Rule.axis) is cut at its steps instead: every plane of
its own faces normal to that joint's axis (twin/cuts.py `steps`), where a stepped
part's hull would fill the corner a neighbour passes through.
A single convex hull fills the part's concavities and so overlaps neighbours
the meshes clear: `build` refuses a whole hull holding more than FAT times its
part's volume unless the Rule cuts it (split, axis) or says why it may stay
(fat_ok: the ratio, and the smallest clearance measured at the certified poses).

Units: mm in the fits, m in the MJCF.
"""

from __future__ import annotations

import warnings
import xml.etree.ElementTree as ET
from contextlib import nullcontext
from fnmatch import fnmatchcase
from typing import NamedTuple

import numpy as np
from OCP.BRep import BRep_Tool
from OCP.TopAbs import TopAbs_FACE, TopAbs_REVERSED
from OCP.TopExp import TopExp_Explorer
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS


from .glb import mesh
from .home import compose, forward, home_q, inverse
from .cuts import split, steps
from .decomp import MAX_PIECES, convex_pieces_many
from .planes import cut_planes
from .fat import fat_report, fatness, flag_fat  # noqa: F401 (fatness: the tests)
from .outer import outer
from .slab import prisms
from .tessellation import CHORD
from core import procpool
from core.units import MM

PAD = CHORD  # mm: how far the true surface may bulge past the tessellation's vertices
TOL = CHORD  # mm: how far a grown hull's few planes may overstep it (twin/outer.py)
FAT = 2.0  # a whole hull holding more than this many times its part's volume is refused (`build`) unless Rule.fat_ok


class Rule(NamedTuple):
    parts: list  # part names (within a leg for RULES)
    shape: str  # hull or slab
    axis: str | None = None  # a hull's joint: cut at its steps normal to it (twin/cuts.py)
    tol: float = TOL  # mm, a hull's (twin/outer.py)
    split: int = 1  # a hull as this many pieces, slabs along its long axis (twin/cuts.py)
    fat_ok: str = ""  # a whole hull past FAT: why it is kept (its measured ratio and smallest clearance)


# role -> Rule. The gimbal's yoke and fork are bodies of their own
# (twin/mjcf.py), so their hulls turn with them: a shape fixed to the rod
# around the yoke would have to be its solid of revolution about Rr, which
# met the neighbouring yoke 4.8 mm early at home. Each half is a hull of its
# own: one hull of both fills the space between them, where the next leg's
# yoke passes (0.01 mm into it at a motion-space pose whose meshes are
# 1.90 mm apart; one per half: 1.65 mm).
RULES = {
    # cut at its steps along A: its end walls reach 12 mm past the body between them, and one hull filled
    # that slot, where its own rod passes at the roll −35° extreme (the hull 6.6 mm off the block there;
    # meshes 2.0 mm apart, the proxies 1.26 mm into each other; cut: 1.74 mm apart). 10 pieces; over zero, home
    # and the SEARCH 13 space's 37 certified poses ≥ 0.212 mm from every proxy it collides with
    "motor_block": Rule(["drive/motor_block"], "decomp"),  # a step cut was 2.83×
    "crank_hub": Rule(["crank/hub"], "hull"),  # meets a rod's end plate at the machine's roll −36° extreme
    "gear_output": Rule(["drive/gearbox/output"], "hull"),  # meets the next leg's rod end plates past a power cut
    # planes cut (twin/planes.py) bring the yokes under the gate (one-axis slabs stay at 2.3–2.4×)
    "crank_yoke_a": Rule(["crank_yoke/clamp_a"], "planes"),
    "crank_yoke_b": Rule(["crank_yoke/clamp_b"], "planes"),
    # a hull, not the least capsule on Rr (its caps stood 2.6 mm past the tube's flat ends)
    "rod": Rule(["rod/rod"], "hull"),
    # a 60 × 22 × 5.4 mm bent plate: its hull is 2.4× the part's volume (5588 vs 2333 mm³), the grown proxy reached
    # 4.7 mm past the plate where the motor block's last piece passes at the SEARCH 13 pitch −36.6° extreme
    # (17.2, 47.0, 16.6, 0.9, −36.6, −23.1): the meshes 1.81 mm apart, the proxies 0.119 mm into each other. In
    # 3 slabs along its long axis (3885 mm³): over zero, home and the 37 certified poses ≥ 0.36 mm from every
    # proxy it collides with
    "end_plate_a": Rule(["rod/end_plate_a"], "hull", split=3),
    # hull 2.40× the part, kept: over zero, home and the 37 certified poses ≥ 0.212 mm from every proxy it collides
    # with (leg 1's motor block, cert pose 14; split it if a space reaches closer; unpowered: evals/contacts.py)
    # 3 slabs (a hull was 2.40× the part and met leg 1's motor block 1.07 mm into it): over zero, home and the 40 poses
    # (zero, home, certified) ≥ 0.685 mm from every proxy it collides with (leg 3's motor block)
    "end_plate_b": Rule(["rod/end_plate_b"], "hull", split=3),
    # each half an L along the rod: one hull filled the step its mount's flange passes (0.004 mm off, SEARCH 7)
    "rod_yoke_a": Rule(["rod_yoke/clamp_a"], "planes"),
    "rod_yoke_b": Rule(["rod_yoke/clamp_b"], "planes"),
    "fork_a": Rule(["fork/half_a"], "hull"),
    "fork_b": Rule(["fork/half_b"], "hull"),
    # planes (was decomp: 48 pieces bridged the clamp slot, the overlap 0.48 mm): 0.33 mm worst overlap with a same-leg clamp
    # over the certified poses, still open (xfail in tests/test_contacts.py)
    "mount_lower": Rule(
        ["mount/plate_lower"], "planes"
    ),  # the yoke's clamps reach its underside; a hull was 1.82x (1.38x in pieces)
    # uncovered until the 108.6 mm crank: leg 1's crank_yoke/clamp_b met leg 2's mount/core (contacts.py, a drag at
    # the plate's edge). Hulls 1.21× and 1.82× the parts (under FAT): every part of the mount has a proxy
    "mount_core": Rule(["mount/core"], "hull"),
    "mount_upper": Rule(["mount/plate_upper"], "hull"),
}
# role -> Rule; a part matched by a `*` pattern gets a proxy of its own,
# named after it (frame/walls/wall_0: px_wall_0)
FRAME = {
    "top_plate": Rule(["frame/top_plate"], "slab"),
    "cover": Rule(["frame/cover"], "hull"),
    "wall": Rule(["frame/walls/*"], "slab"),
}
# every proxy contact: as stiff as the R1 stop (space/constrain.py LIMIT_SOLREF,
# MuJoCo's default solimp); μ ASSUMED (printed PLA on PLA and aluminium). The ball's
# geom has priority 1 (hw/ball.py): its own parameters win where it hits a proxy
CONTACT = {
    "condim": "3",
    "margin": "0",
    "solref": "0.002 1",
    "solimp": "0.9 0.95 0.001",
    "friction": "0.3 0.005 0.0001",
}
DYN = 4  # the proxies' contype and conaffinity bit (the plate cylinder's too): the ball's is 1, the
# parts' and table's for the ball PARTS 2 (plant/hit.py), so neither meets a proxy through it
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
            # OCCT orders a face's nodes by its surface's normal: a reversed face (or a mirroring Location)
            # turns them, so every triangle faces out (twin/cuts.py reads the outward normals)
            turn = (ex.Current().Orientation() == TopAbs_REVERSED) != tr.IsNegative()
            pts += [tri.Node(k).Transformed(tr).Coord() for k in range(1, tri.NbNodes() + 1)]
            for k in range(1, tri.NbTriangles() + 1):
                a, b, c = tri.Triangle(k).Get()
                tris.append(
                    [base + a - 1, base + c - 1, base + b - 1] if turn else [base + a - 1, base + b - 1, base + c - 1]
                )
        ex.Next()
    if not pts:
        raise ValueError(f"part {part.id} has no triangulation")
    return np.array(pts), np.array(tris, int)


def _axis(g: dict, joint: str, frame) -> tuple[np.ndarray, np.ndarray, int]:
    """(point mm, unit direction, index) of a leg's joint axis at pose 0, in
    an MJCF body's frame (CAD -> world at pose 0); the axis rides kin body k."""
    k = next(k for k, j in enumerate(g["joints"]) if j["name"] == joint)
    R, t = compose(inverse(frame), forward(g, home_q(g))[k])
    w = R @ g["joints"][k]["dir"]
    return R @ g["joints"][k]["point"] + t, w / np.linalg.norm(w), k


def _mesh(nm: str | None, wanted: list, where: dict, names: dict, mesh_of) -> tuple:
    """(body, part ids, points mm in the body's frame, faces) of the parts a proxy wraps."""
    ids = [pid for pid in where if names[pid] in wanted]
    if len(ids) != len(wanted):
        raise ValueError(f"proxy {nm}: want {wanted}, found {[names[p] for p in ids]}")
    body = {where[pid][0] for pid in ids}
    if len(body) != 1:
        raise ValueError(f"proxy {nm} spans bodies {sorted(body)}")
    meshes = [mesh_of(where[pid][1]) for pid in ids]
    pts = np.vstack([V @ where[pid][2][0].T + where[pid][2][1] for pid, (V, _) in zip(ids, meshes, strict=True)])
    faces = np.vstack([F + sum(len(V) for V, _ in meshes[:k]) for k, (_, F) in enumerate(meshes)])
    return body.pop(), ids, pts, faces


def build(bodies: dict, catalog: dict, rig: dict, mesh_of=tessellation) -> dict:
    """{geom name: proxy} for every rule (in every leg): {body, parts (ids), verts (its hull's)} in its
    MJCF body's frame (twin/mjcf.layout), mm. A slab is hulls named `<name>.<k>`."""
    names = {pid: e["name"] for pid, e in catalog["parts"].items()}
    where = {p.id: (body, p, rel) for body, b in bodies.items() for p, _, rel in b["solids"]}
    jobs = _jobs(rig, names)
    out, flagged = {}, []
    dec = {
        nm: _mesh(nm, wanted, where, names, mesh_of)
        for nm, _, rule, wanted in jobs
        if rule.shape in ("decomp", "planes")
    }
    pieces = dict(
        zip(dec, convex_pieces_many([(pts, faces, MAX_PIECES) for _, _, pts, faces in dec.values()]), strict=True)
    )  # pass 1: one batch
    workers = procpool.size(
        len(jobs)
    )  # the parts and the jobs are independent: one worker process each, in order (core/procpool.py)
    with procpool.pool(workers) if workers > 1 else nullcontext() as ex:
        run = ex.map if ex is not None else map
        pieces |= cut_planes(
            {nm: (dec[nm][2], dec[nm][3], rule.tol) for nm, _, rule, _ in jobs if rule.shape == "planes"},
            pieces,
            PAD,
            run,
        )
        specs = []
        for nm, g, rule, wanted in jobs:
            body, ids, pts, faces = dec[nm] if nm in dec else _mesh(nm, wanted, where, names, mesh_of)
            specs.append((nm, g, rule, bodies[body]["frame"], body, ids, pts, faces, pieces.get(nm)))
        for geoms, flags in run(_job_task, specs):
            out |= geoms
            flagged += flags
    if flagged:  # listed, not refused: the contact probe (evals/contacts.py) decides which overhang a neighbour reaches
        warnings.warn(fat_report(flagged), stacklevel=2)
    return out


def _jobs(rig: dict, names: dict) -> list:
    """(geom name, its leg or None, rule, the catalog names of its parts): every leg's rules, then the frame's (a wildcard rule
    covers each matching part on its own)."""
    jobs = [
        (name(role, g["index"]), g, rule, [f"legs/leg_{g['index']}/{w}" for w in rule.parts])
        for g in rig["legs"]
        for role, rule in RULES.items()
    ]
    for role, rule in FRAME.items():
        each = [n for n in names.values() for pat in rule.parts if "*" in pat and fnmatchcase(n, pat)]
        jobs += [(covering(n), None, rule, [n]) for n in sorted(each)] or [(f"px_{role}", None, rule, rule.parts)]
    return jobs


def _job_task(spec: tuple) -> tuple[dict, list]:
    """One job's geoms and the proxies it flags (a pool worker's job: top level, picklable; `spec` is _job_geoms' arguments)."""
    flagged: list = []
    nm, g, rule, frame, body, ids, pts, faces, pieces = spec
    return _job_geoms(nm, g, rule, frame, body, ids, pts, faces, pieces, flagged), flagged


def _job_geoms(
    nm: str, g: dict | None, rule, frame, body: str, ids: list, pts, faces, pieces: list | None, flagged: list
) -> dict:
    """The geoms of one job: one per convex piece (`<nm>.<k>`) for a decomposed or cut part, a slab, or a split or stepped hull;
    otherwise the job's single hull. `pieces`: a decomposed or cut part's convex pieces; `frame`: its body's frame."""
    px = {"body": body, "parts": ids, "leg": g["index"] if g is not None else None}
    if pieces is not None:  # a decomposed or planes part (build's pieces hold exactly those): one geom per convex piece
        return _piece_geoms(nm, px, rule, pieces, pts, faces, flagged)
    if rule.shape == "slab" or rule.split > 1 or (rule.shape == "hull" and rule.axis):
        cut = _cut(g, rule, frame, pts, faces)
        return _piece_geoms(nm, px, rule, cut, pts, faces, flagged)
    grown = outer(pts, PAD + rule.tol, rule.tol)
    flag_fat(nm, rule, [pts], [grown], pts, faces, flagged)
    return {nm: {**px, "verts": grown}}


def _piece_geoms(nm: str, px: dict, rule, pieces: list, pts, faces, flagged: list) -> dict:
    grown = [outer(piece, PAD + rule.tol, rule.tol) for piece in pieces]
    flag_fat(nm, rule, pieces, grown, pts, faces, flagged)
    return {f"{nm}.{k}": {**px, "verts": g} for k, g in enumerate(grown)}


def _cut(g: dict | None, rule, frame, pts, faces) -> list:
    """The convex pieces of a slab (prisms), a part split into `rule.split` pieces, or a hull cut at its steps on a leg joint."""
    if rule.shape == "slab":
        return prisms(pts, faces)
    if rule.split > 1:
        return split(pts, faces, rule.split)
    assert g is not None and rule.axis is not None  # a hull cut at its steps: a leg part's, on a leg joint
    return steps(pts, faces, _axis(g, rule.axis, frame)[1])


def fmt_vec(v, k: float = MM) -> str:
    return " ".join(f"{x * k:.12g}" for x in np.ravel(v))


def assets(asset: ET.Element, proxies: dict) -> None:
    """Each hull as an inline mesh (vertices only: MuJoCo takes their hull)."""
    for nm, px in proxies.items():
        ET.SubElement(asset, "mesh", name=nm, vertex=fmt_vec(px["verts"]))


def geoms(parent: ET.Element, body: str, proxies: dict) -> None:
    """The proxies of `body` as geoms of `parent`, colliding (DYN); the world's in static bodies of their
    own (`static`), where `excludes` can name them."""
    for nm, px in proxies.items():
        if px["body"] != body:
            continue
        at = parent
        if body == "world":
            want = static(px)
            at = next((b for b in parent.findall("body") if b.get("name") == want), None) or ET.SubElement(
                parent, "body", name=want
            )
        ET.SubElement(
            at,
            "geom",
            {
                "type": "mesh",
                "mesh": nm,
                "name": nm,
                "contype": str(DYN),
                "conaffinity": str(DYN),
                "group": "3",
                "rgba": RGBA,
                **CONTACT,
            },
        )


def static(px: dict) -> str:
    """The static body a world proxy is put in: its leg's drive (drive<i>), or the frame."""
    return f"drive{px['leg']}" if px["leg"] is not None else "frame"


def excludes(root: ET.Element, legs, proxies: dict) -> None:
    """<contact><exclude>, each with its proof (plant/through.py `apart` checks every non-colliding pair):
    crank<i> × drive<i>: one joint (A) moves them; swept over ±180° (joint_limits JSON) the crank's parts meet
    its drive's only in the bore, by design; mount<i> × plate, mount × mount: bolted, rigid together."""
    contact = root.find("contact")
    if contact is None:
        contact = ET.SubElement(root, "contact")
    statics = {static(px) for px in proxies.values() if px["body"] == "world"}
    for i in legs:
        if f"drive{i}" in statics:
            ET.SubElement(contact, "exclude", body1=f"crank{i}", body2=f"drive{i}")
        ET.SubElement(contact, "exclude", body1=f"mount{i}", body2="plate")
    for a in legs:
        for b in legs:
            if a < b:
                ET.SubElement(contact, "exclude", body1=f"mount{a}", body2=f"mount{b}")
