"""Crank extension e (cad/plate_design.json "e", mm): every leg's crank chain
(crank, crank_yoke, rod, rod_yoke, fork, mount) slides e mm outward along
its motor axis A, and a printed spacer — the output hub's radius, i.e. the
bore of the output pulley's base bearing — fills the gap from the crank
hub's old gearbox-side face to its new one. The gearbox stays put. Mounts are
bolted to the plate afterwards (rig.py), so the plate design (r, beta) keeps
its meaning; home is re-solved there. Same operation as the retired JS variant
extend(), which the retired design study used on the built twin.

With the built hub (twin/hub.py, cad/arm.step) the extension is the part's:
seat_hub bolts it flush on the output pulley of every leg (the export's place
along A is not the assembly: user, 2026-11-27, pulley face to crank shaft
13 mm on the built machine, the flush seat; the export had the hub 3 mm up),
and the rest of the chain moves the e every copy measures (the same on all
legs; negative: the built crank nearer the gearbox than the CAD's).
"""

from __future__ import annotations

import re
from dataclasses import replace

import numpy as np
from build123d import Solid
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

from .hub import FIT_MM, install, seat_of
from .rig import BODIES
from .step_parts import Part

ID_BASE = 200  # spacer part ids "200-<leg>#0" (gearbox parts use 100 + leg)


def hub_radius(supports: list[dict]) -> float:
    """Output-hub radius (mm): half the bore of the larger output bearing."""
    bores = [int(m[1]) for s in supports if (m := re.match(r"bearing_(\d+)x\d+x\d+", s["name"]))]
    if len(bores) != len(supports):
        raise ValueError(f"output supports without a bearing size: {supports}")
    return max(bores) / 2


def _translated(solid: Solid, d: np.ndarray) -> Solid:
    """Copy with the translation baked into the geometry (a TopLoc location
    would reach the GLB as a node transform, which the viewer rejects)."""
    tr = gp_Trsf()
    tr.SetTranslation(gp_Vec(*map(float, d)))
    return Solid(TopoDS.Solid(BRepBuilderAPI_Transform(solid.wrapped, tr, True).Shape()))


def _spacer(parts: list[Part], catalog: dict, i: int, foot: np.ndarray, a_dir: np.ndarray, r: float, h: float) -> Part:
    """Leg i's spacer: a cylinder r x h from foot along A, named crank/extension (it joins the crank body)."""
    hub = next(p for p in parts if catalog["parts"].get(p.id, {}).get("name") == f"legs/leg_{i}/crank/hub")
    solid = Solid(
        TopoDS.Solid(
            BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(*map(float, foot)), gp_Dir(*map(float, a_dir))), r, h).Shape()
        )
    )
    part = Part(idx=(ID_BASE, i), path=("crank_extension",), solid=solid, color=hub.color)
    if part.id in catalog["parts"]:
        raise ValueError(f"spacer id {part.id} already in the catalog")
    catalog["parts"][part.id] = {
        "name": f"legs/leg_{i}/crank/extension",
        "cad_body": "",
        "color": catalog["parts"][hub.id]["color"],
        "finish": "matte",
    }
    return part


def _face(parts: list[Part], catalog: dict, i: int, a_pt: np.ndarray, a_dir: np.ndarray) -> float:
    """Leg i's hub gearbox-side end along A: a planar face normal to A, so its vertices carry the extreme (the retired JS variant took it from the mesh)."""
    hub = next(p for p in parts if catalog["parts"].get(p.id, {}).get("name") == f"legs/leg_{i}/crank/hub")
    return min(float((np.array([v.X, v.Y, v.Z]) - a_pt) @ a_dir) for v in hub.solid.vertices())


def seat_hub(parts: list[Part], catalog: dict, hub: Part) -> tuple[list[Part], float, float]:
    """Parts with every leg's hub the built one, bolted flush on the output pulley (its gearbox-side face on the CAD
    hub's, wherever the file puts it along A), and the rest of each crank chain moved by the measured e ->
    (parts, e, the file's face offset along A). catalog updated in place."""
    at, a_k = seat_of(parts, catalog, hub)
    names = {pid: entry["name"] for pid, entry in catalog["parts"].items()}
    out, es = install(parts, catalog, replace(hub, solid=_translated(hub.solid, -a_k * at)))
    if np.ptp(es) > FIT_MM:
        raise ValueError(f"crank hub copies realize different e: {[round(x, 4) for x in es]} mm")
    e = float(np.mean(es))
    for i, g in enumerate(catalog["legs"]):
        a_dir = np.asarray(g["A"][1], float)
        chain, hub_name = tuple(f"legs/leg_{i}/{b}/" for b in BODIES), f"legs/leg_{i}/crank/hub"
        out = [
            replace(p, solid=_translated(p.solid, a_dir * e))
            if names[p.id].startswith(chain) and names[p.id] != hub_name
            else p
            for p in out
        ]
    return out, e, at


def extend(parts: list[Part], catalog: dict, e: float, hub_r: float) -> list[Part]:
    """Parts with every crank chain moved out by e and its spacer added; catalog updated in place (the spacer
    joins the crank body by name)."""
    if e < 0:
        raise ValueError(f"crank extension e = {e} mm: must be >= 0")
    if e == 0:
        return parts
    names = {pid: entry["name"] for pid, entry in catalog["parts"].items()}
    out, spacers = list(parts), []
    for i, g in enumerate(catalog["legs"]):
        a_pt, a_dir = (np.asarray(v, float) for v in g["A"])
        chain = tuple(f"legs/leg_{i}/{b}/" for b in BODIES)
        s0 = _face(parts, catalog, i, a_pt, a_dir)
        out = [replace(p, solid=_translated(p.solid, a_dir * e)) if names[p.id].startswith(chain) else p for p in out]
        spacers.append(_spacer(parts, catalog, i, a_pt + a_dir * s0, a_dir, hub_r, e))
    return out + spacers
