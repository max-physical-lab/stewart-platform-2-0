"""Crank extension e (cad/plate_design.json "e", mm): every leg's crank chain
(crank, crank_yoke, rod, rod_yoke, fork, mount) slides e mm outward along
its motor axis A, and a printed spacer — the output hub's radius, i.e. the
bore of the output pulley's base bearing — fills the gap from the crank
hub's old gearbox-side face to its new one. The gearbox stays put. Mounts are
bolted to the plate afterwards (rig.py), so the plate design (r, beta) keeps
its meaning; home is re-solved there. Same operation as design/variant.mjs
extend(), which the design study uses on the built twin.
"""

from __future__ import annotations

import re
from dataclasses import replace

import numpy as np
from build123d import Solid
from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.BRepPrimAPI import BRepPrimAPI_MakeCylinder
from OCP.gp import gp_Ax2, gp_Dir, gp_Pnt, gp_Trsf, gp_Vec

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
    return Solid(BRepBuilderAPI_Transform(solid.wrapped, tr, True).Shape())


def extend(parts: list[Part], catalog: dict, e: float, hub_r: float) -> list[Part]:
    """Parts with every crank chain moved out by e and its spacer added;
    catalog updated in place (the spacer joins the crank body by name)."""
    if e < 0:
        raise ValueError(f"crank extension e = {e} mm: must be >= 0")
    if e == 0:
        return parts
    names = {pid: entry["name"] for pid, entry in catalog["parts"].items()}
    out, spacers = list(parts), []
    for i, g in enumerate(catalog["legs"]):
        a_pt, a_dir = (np.asarray(v, float) for v in g["A"])
        chain = tuple(f"legs/leg_{i}/{b}/" for b in BODIES)
        hub = next((p for p in parts if names[p.id] == f"legs/leg_{i}/crank/hub"), None)
        if hub is None:
            raise ValueError(f"leg {i}: no part legs/leg_{i}/crank/hub")
        # gearbox-side end of the hub along A: a planar face normal to A, so its
        # vertices carry the extreme (design/variant.mjs takes it from the mesh)
        s0 = min((np.array([v.X, v.Y, v.Z]) - a_pt) @ a_dir for v in hub.solid.vertices())
        out = [replace(p, solid=_translated(p.solid, a_dir * e)) if names[p.id].startswith(chain) else p
               for p in out]
        foot = a_pt + a_dir * s0
        spacer = Solid(BRepPrimAPI_MakeCylinder(gp_Ax2(gp_Pnt(*map(float, foot)), gp_Dir(*map(float, a_dir))),
                                                hub_r, e).Shape())
        part = Part(idx=(ID_BASE, i), path=("crank_extension",), solid=spacer, color=hub.color)
        if part.id in catalog["parts"]:
            raise ValueError(f"spacer id {part.id} already in the catalog")
        spacers.append(part)
        catalog["parts"][part.id] = {"name": f"legs/leg_{i}/crank/extension", "cad_body": "",
                                     "color": catalog["parts"][hub.id]["color"], "finish": "matte"}
    return out + spacers
