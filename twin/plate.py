"""Parametric moving plate: the CAD plate's design, re-laid out.

The Shapr3D plate is a plain disk (r 110, 6 mm) with six M3 clearance-hole
triangles, one per mount. A plate design (cad/plate_design.json, chosen by
design/study.mjs) moves every triangle to radius r at pair angle ±beta (pairs
at 90/210/330 deg), turning it with its azimuth so the mount keeps its
orientation to the radial direction, and sets the disk radius. Which holes
form a mount's triangle comes from the bolting (the plate alone is
ambiguous: its 18 holes admit 9 partitions into equilateral triangles). Everything
downstream (bolting, rig, home) is re-derived from this geometry by
mating.py / rig.py, so the built rig independently checks the design model.
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import numpy as np
from build123d import Align, Cylinder, Pos

from .mating import plate_holes
from .step_parts import Part

PAIRS = (90.0, 210.0, 330.0)
HOLE_R = 1.8  # mm, as in the CAD plate (M3 clearance)


def _wrap(a: float) -> float:
    return (a + 180.0) % 360.0 - 180.0


def relayout(tri: np.ndarray, r: float, beta: float) -> np.ndarray:
    """Move one hole triangle: centroid to radius r at its pair angle ±beta."""
    c = tri.mean(0)
    az = np.degrees(np.arctan2(c[1], c[0]))
    pair = min(PAIRS, key=lambda p: abs(_wrap(az - p)))
    new = np.radians(pair + np.sign(_wrap(az - pair)) * beta)
    rot = new - np.radians(az)
    rz = np.array([[np.cos(rot), -np.sin(rot), 0], [np.sin(rot), np.cos(rot), 0], [0, 0, 1]])
    moved = tri @ rz.T
    target = np.array([r * np.cos(new), r * np.sin(new), 0.0])
    shift = target - moved.mean(0)
    shift[2] = 0.0
    return moved + shift


def design_plate(plate: Part, design: dict, bolted: list[np.ndarray]) -> Part:
    """The CAD plate re-laid out per `design` {r, beta, radius} (mm, deg);
    `bolted` = each mount's hole triangle (rig legs[i].plate_holes)."""
    holes, under, _ = plate_holes(plate)
    used = np.concatenate(bolted)
    match = [int(np.argmin(np.linalg.norm(holes - u, axis=1))) for u in used]
    if (len(used) != len(holes) or sorted(match) != list(range(len(holes)))
            or max(np.linalg.norm(holes[m] - u) for m, u in zip(match, used)) > 1e-6):
        raise ValueError("mount hole triangles must use every plate hole exactly once")
    bb = plate.solid.bounding_box()
    thick = bb.max.Z - bb.min.Z
    disk = Pos(0, 0, bb.min.Z) * Cylinder(design["radius"], thick,
                                          align=(Align.CENTER, Align.CENTER, Align.MIN))
    for tri in bolted:
        for p in relayout(tri, design["r"], design["beta"]):
            disk -= Pos(p[0], p[1], bb.min.Z) * Cylinder(
                HOLE_R, thick, align=(Align.CENTER, Align.CENTER, Align.MIN))
    if abs(under[2] - bb.min.Z) > 1e-6:
        raise ValueError("plate underside is not its lowest face")
    solids = disk.solids()
    if len(solids) != 1:
        raise ValueError(f"designed plate is {len(solids)} solids")
    return replace(plate, solid=solids[0])


def load_design(path: Path) -> dict | None:
    return json.loads(path.read_text()) if path.exists() else None
