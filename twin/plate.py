"""Parametric moving plate: the CAD plate's design, re-laid out.

The Shapr3D plate is a plain disk (r 110, 6 mm) with six M3 clearance-hole
triangles, one per mount. A plate design (cad/plate_design.json, chosen by the retired JS design study) moves every triangle to radius r at pair angle ±beta (pair
azimuths measured from the CAD layout, pair_centers), turning it with its azimuth so the mount keeps its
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

from .mating import hole_radius, plate_holes
from .step_parts import Part


def _wrap(a: float) -> float:
    return (a + 180.0) % 360.0 - 180.0


def pair_centers(bolted: list[np.ndarray]) -> list[float]:
    """Plate pair azimuths (deg) of the CAD layout: every mount's triangle
    centroid with its nearest neighbour, circular mean of the two."""
    az = [float(np.degrees(np.arctan2(c[1], c[0]))) for c in (t.mean(0) for t in bolted)]
    centers = set()
    for i, a in enumerate(az):
        j = min((j for j in range(len(az)) if j != i), key=lambda j: abs(_wrap(az[j] - a)))
        centers.add(round(_wrap(a + _wrap(az[j] - a) / 2), 9))
    if len(centers) * 2 != len(az):
        raise ValueError(f"mounts do not pair up: azimuths {az}")
    return sorted(centers)


def relayout(tri: np.ndarray, r: float, beta: float, pairs: list[float]) -> np.ndarray:
    """Move one hole triangle: centroid to radius r at its pair angle ±beta."""
    c = tri.mean(0)
    az = np.degrees(np.arctan2(c[1], c[0]))
    pair = min(pairs, key=lambda p: abs(_wrap(az - p)))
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
    `bolted` = each mount's hole triangle (rig legs[i].plate_holes) on the CAD plate;
    its holes are the CAD plate's (twin/mating.py hole_radius: M3 clearance, 1.8)."""
    pairs = pair_centers(bolted)
    hole_r = hole_radius(plate)
    holes, under, _ = plate_holes(plate)
    used = np.concatenate(bolted)
    match = [int(np.argmin(np.linalg.norm(holes - u, axis=1))) for u in used]
    if (len(used) != len(holes) or sorted(match) != list(range(len(holes)))
            or max(np.linalg.norm(holes[m] - u) for m, u in zip(match, used, strict=True)) > 1e-6):
        raise ValueError("mount hole triangles must use every plate hole exactly once")
    bb = plate.solid.bounding_box()
    thick = bb.max.Z - bb.min.Z
    disk = Pos(0, 0, bb.min.Z) * Cylinder(design["radius"], thick,
                                          align=(Align.CENTER, Align.CENTER, Align.MIN))
    for tri in bolted:
        for p in relayout(tri, design["r"], design["beta"], pairs):
            disk -= Pos(p[0], p[1], bb.min.Z) * Cylinder(
                hole_r, thick, align=(Align.CENTER, Align.CENTER, Align.MIN))
    if abs(under[2] - bb.min.Z) > 1e-6:
        raise ValueError("plate underside is not its lowest face")
    solids = disk.solids()
    if len(solids) != 1:
        raise ValueError(f"designed plate is {len(solids)} solids")
    return replace(plate, solid=solids[0])


def load_design(path: Path) -> dict | None:
    return json.loads(path.read_text()) if path.exists() else None
