"""Redesigned crank hub (cad/crank_hub.step): the crank extension e built
into the part instead of a printed spacer under it. The file is the user's
Shapr3D export of one leg's hub (body `主體 125 (n)`) in assembly
coordinates. Its gearbox-side face sits where the CAD hub's does; the arm
bore (the crank shaft's seat) and everything beyond it sit e mm further out
along the motor axis A.

Every leg gets a copy by the rotation taking the exported instance's CAD hub
onto that leg's CAD hub: six identical printed parts. The CAD hub is
mirror-symmetric, so its mirror copies on the odd legs are reached by a
rotation too. e is measured on each copy, never assumed: the shift along A of
the bore coaxial with that leg's CAD crank shaft.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import numpy as np

from .features import cylinder_axes
from .gearbox import _moved, register
from .step_parts import Part, load_parts

FIT_MM = 1e-3  # bore axis miss, gearbox-face offset (mm)


def load(step: Path) -> Part:
    parts = load_parts(step)
    if len(parts) != 1:
        raise ValueError(f"{step}: {len(parts)} solids, want the hub alone")
    return parts[0]


def _span(solid, a_pt, a_dir) -> tuple[float, float]:
    s = [(np.array([v.X, v.Y, v.Z]) - a_pt) @ a_dir for v in solid.vertices()]
    return min(s), max(s)


def _bore_shift(old, new, shaft: dict, a_dir) -> float:
    """Shift along A from old's bore coaxial with the shaft to new's bore of
    the same radii: the two axes must differ by a move along A only."""
    u = shaft["dir"]

    def offset(g):  # from the shaft axis line to g's (parallel) axis line
        d = g["foot"] - shaft["foot"]
        return d - (d @ u) * u

    def parallel(solid):
        return [g for g in cylinder_axes(solid) if np.linalg.norm(np.cross(g["dir"], u)) < 1e-6]

    seat = [g for g in parallel(old) if np.linalg.norm(offset(g)) < FIT_MM]
    if len(seat) != 1:
        raise ValueError(f"CAD hub: {len(seat)} bores coaxial with the crank shaft, want 1")
    seat = seat[0]
    hits = []
    for g in parallel(new):
        if g["radii"] == seat["radii"]:
            o = offset(g)
            s = o @ a_dir
            if np.linalg.norm(o - s * a_dir) < FIT_MM:
                hits.append(float(s))
    if len(hits) != 1:
        raise ValueError(f"new hub: {len(hits)} bores r {seat['radii']} on the shaft line moved along A, want 1")
    return hits[0]


def install(parts: list[Part], catalog: dict, hub: Part) -> tuple[list[Part], list[float]]:
    """Parts with every leg's CAD hub replaced by a copy of `hub` (same part
    id, so the catalog keeps its name), and each copy's measured e (mm)."""
    names = {pid: entry["name"] for pid, entry in catalog["parts"].items()}
    by = {names[p.id]: p for p in parts}
    axes = [tuple(np.asarray(v, float) for v in g["A"]) for g in catalog["legs"]]
    cad = [by[f"legs/leg_{i}/crank/hub"] for i in range(len(axes))]
    c = hub.solid.center()
    k = min(range(len(cad)), key=lambda i: (cad[i].solid.center() - c).length)
    copies, es = {}, []
    for i, old in enumerate(cad):
        r, t = register(cad[k].solid, old.solid, axes[k], axes[i], proper=True)
        new = _moved(hub, r, t, i).solid
        lo_old, lo_new = _span(old.solid, *axes[i])[0], _span(new, *axes[i])[0]
        if abs(lo_new - lo_old) > FIT_MM:
            raise ValueError(f"leg {i}: new hub's gearbox-side face {lo_new - lo_old:+.4f} mm off the CAD hub's")
        shaft = cylinder_axes(by[f"legs/leg_{i}/crank/shaft"].solid)[0]
        es.append(_bore_shift(old.solid, new, shaft, axes[i][1]))
        copies[old.id] = new
    return [replace(p, solid=copies[p.id]) if p.id in copies else p for p in parts], es
