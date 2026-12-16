"""608ZZ bearings in every passive joint: cad/608zz.step placed in each seat.

The leg CAD has the seats but no bearings: Ø22.2 bores, 7.0–7.2 mm deep,
two per passive axis (Rc, R1 in crank_yoke; Rr, R2 in rod_yoke; R3 in
mount), so 10 per leg. A seat is a run of coaxial bore faces of one body
(the clamp halves of a split yoke share a bore); the bearing is centered in
it. The outer ring and the shield/ball cage ride the housing; the inner
ring rides the body across the joint (CHILD). All are enclosed by their
housings, so they do not collide (as the gearbox internals).

Mass: the vendor model (outer, inner, cage incl. balls and shields) at the
`bearing` density of twin/materials.json weighs the datasheet 12 g; the
build refuses a model that does not (another file would need its own).
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np
from build123d import GeomType, Solid
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.gp import gp_Trsf
from OCP.TopLoc import TopLoc_Location
from OCP.TopoDS import TopoDS

from .catalog import _srgb
from .features import cylinder_axes, cylinder_of
from .materials import density
from .model import ROOT
from .step_parts import Part, load_parts

STEP = ROOT / "cad" / "608zz.step"
MASS_G, MASS_TOL = 12.0, 0.01  # datasheet (608-2Z), relative
OD, WIDTH = 22.0, 7.0  # mm
BORE_R = (11.0, 11.25)  # seat radius window: Ø22 + print clearance
SEAT_LEN = (6.95, 7.4)  # mm: a seat holds one 7 mm bearing
PARALLEL, COAXIAL_MM, TOUCH_MM = 0.9999, 0.05, 0.01
# joint -> (housing body, the part whose axis names it, or None, child body)
JOINTS = {
    "Rc": ("crank_yoke", "crank/shaft", "crank"),
    "R1": ("crank_yoke", None, "rod"),
    "Rr": ("rod_yoke", "rod/rod", "rod"),
    "R2": ("rod_yoke", None, "fork"),
    "R3": ("mount", None, "fork"),
}
PER_AXIS = 2


def load() -> dict[str, Part]:
    """{outer, inner, cage}: the bearing about +Y through the origin, checked."""
    parts = {p.path[-1].split(":")[0].lower(): p for p in load_parts(STEP, "brg")}
    if set(parts) != {"outer", "inner", "cage"}:
        raise ValueError(f"{STEP.name}: expected Outer/Inner/Cage solids, got {sorted(parts)}")
    bb = parts["outer"].solid.bounding_box()
    size = np.array([bb.size.X, bb.size.Y, bb.size.Z])
    if not np.allclose(size, [OD, WIDTH, OD], atol=0.01) or not np.allclose(
        [bb.center().X, bb.center().Y, bb.center().Z], 0, atol=0.01
    ):
        raise ValueError(f"{STEP.name}: outer ring {size} not a 608 about +Y at the origin")
    grams = sum(p.solid.volume for p in parts.values()) * density("bearing") * 1e-3
    if abs(grams / MASS_G - 1) > MASS_TOL:
        raise ValueError(f"{STEP.name} weighs {grams:.2f} g at the bearing density, not {MASS_G} g")
    return parts


def _bores(solids: list[Part]) -> list[dict]:
    """Seat-radius bore faces of a body: {dir, foot, lo, hi} (axial extent)."""
    out = []
    for p in solids:
        for f in p.solid.faces():
            if f.geom_type != GeomType.CYLINDER:
                continue
            ax, r = cylinder_of(f)
            if not BORE_R[0] <= r <= BORE_R[1]:
                continue
            d = np.array([ax.direction.X, ax.direction.Y, ax.direction.Z])
            o = np.array([ax.position.X, ax.position.Y, ax.position.Z])
            s = np.array([[v.X, v.Y, v.Z] for v in f.vertices()]) @ d
            out.append({"dir": d, "foot": o - (o @ d) * d, "lo": s.min(), "hi": s.max()})
    return out


def _seats(bores: list[dict]) -> list[dict]:
    """Coaxial bores merged into seats: {dir, foot, lo, hi} per axis, per run."""
    axes: list[dict] = []
    for b in bores:
        for a in axes:
            c = a["dir"] @ b["dir"]
            if abs(c) > PARALLEL and np.linalg.norm(a["foot"] - b["foot"]) < COAXIAL_MM:
                # extents along the axis's own direction: a face may report it reversed
                a["runs"].append((b["lo"], b["hi"]) if c > 0 else (-b["hi"], -b["lo"]))
                break
        else:
            axes.append({"dir": b["dir"], "foot": b["foot"], "runs": [(b["lo"], b["hi"])]})
    seats = []
    for a in axes:
        merged: list[list[float]] = []
        for lo, hi in sorted(a["runs"]):
            if merged and lo <= merged[-1][1] + TOUCH_MM:
                merged[-1][1] = max(merged[-1][1], hi)
            else:
                merged.append([lo, hi])
        seats += [{"dir": a["dir"], "foot": a["foot"], "lo": lo, "hi": hi} for lo, hi in merged]
    return seats


def _placed(p: Part, d: np.ndarray, center: np.ndarray, idx: tuple) -> Part:
    """Copy of a bearing solid with its +Y axis along d, centered at center."""
    x = np.cross(d, [0, 0, 1.0] if abs(d[2]) < 0.9 else [1.0, 0, 0])
    x /= np.linalg.norm(x)
    r = np.column_stack([x, d, np.cross(x, d)])
    tr = gp_Trsf()
    tr.SetValues(
        r[0, 0], r[0, 1], r[0, 2], center[0], r[1, 0], r[1, 1], r[1, 2], center[1], r[2, 0], r[2, 1], r[2, 2], center[2]
    )
    shape = p.solid.wrapped  # bake its STEP instance location in: the GLB wants CAD coordinates
    tr.Multiply(shape.Location().Transformation())
    moved = BRepBuilderAPI_Transform(shape.Located(TopLoc_Location()), tr, True).Shape()
    return replace(p, idx=idx + p.idx, solid=Solid(TopoDS.Solid(moved)))


def install(parts: list[Part], catalog: dict) -> list[Part]:
    """Parts with every leg's bearings in; catalog updated in place."""
    brg = load()
    names = {pid: e["name"] for pid, e in catalog["parts"].items()}
    out = list(parts)
    for i in range(len(catalog["legs"])):
        root = f"legs/leg_{i}"
        body = lambda b: [p for p in parts if names[p.id].startswith(f"{root}/{b}/")]  # noqa: B023 body is called in this iteration of i only (line 131), so root is the current leg
        named = {n: p for p in parts if (n := names[p.id]).startswith(root)}
        found: dict[str, list[dict]] = {}
        for housing in dict.fromkeys(h for h, _, _ in JOINTS.values()):
            joints = [j for j, (h, _, _) in JOINTS.items() if h == housing]
            ref = {j: cylinder_axes(named[f"{root}/{JOINTS[j][1]}"].solid)[0] for j in joints if JOINTS[j][1]}
            for s in _seats(_bores(body(housing))):
                j = next((j for j, a in ref.items() if abs(a["dir"] @ s["dir"]) > PARALLEL), None)
                j = j or next(j for j in joints if j not in ref)
                found.setdefault(j, []).append(s)
        for j, seats in found.items():
            bad = [round(s["hi"] - s["lo"], 2) for s in seats if not SEAT_LEN[0] <= s["hi"] - s["lo"] <= SEAT_LEN[1]]
            if len(seats) != PER_AXIS or bad:
                raise ValueError(f"{root} {j}: {len(seats)} seats, lengths off {bad}")
        if set(found) != set(JOINTS):
            raise ValueError(f"{root}: bearing seats found for {sorted(found)}, need {sorted(JOINTS)}")
        for jk, (j, (housing, _, child)) in enumerate(JOINTS.items()):
            for k, s in enumerate(sorted(found[j], key=lambda s: s["lo"])):
                center = s["foot"] + s["dir"] * (s["lo"] + s["hi"]) / 2
                for role, p in brg.items():
                    q = _placed(p, s["dir"], center, (i, jk, k))
                    on = child if role == "inner" else housing
                    out.append(q)
                    catalog["parts"][q.id] = {
                        "name": f"{root}/{on}/bearing_{j}_{k + 1}_{role}",
                        "color": _srgb(p.color),
                        "cad_body": p.body,
                        "finish": "bearing",
                        "collide": False,
                    }
    return out
