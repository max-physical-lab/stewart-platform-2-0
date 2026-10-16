"""Analytic surface features of a solid: coaxial cylinder groups + spheres.

These are the raw evidence for joints: a revolute joint shows up as a
cylinder axis shared by two parts, a ball joint as a sphere center shared
by two parts.
"""

from __future__ import annotations

import numpy as np
from build123d import GeomType, Solid
from OCP.BRepAdaptor import BRepAdaptor_Surface

ANG_TOL = 1e-3  # |cross(a,b)| below this -> parallel
POS_TOL = 0.05  # mm


def _vec(v) -> np.ndarray:
    return np.array([v.X, v.Y, v.Z])


def _canon(axis: np.ndarray) -> np.ndarray:
    """Unit axis with a deterministic sign (largest component positive)."""
    a = axis / np.linalg.norm(axis)
    return a if a[np.argmax(np.abs(a))] > 0 else -a


def _foot(p: np.ndarray, a: np.ndarray) -> np.ndarray:
    """Point on the line (through p, dir a) closest to the origin."""
    return p - np.dot(p, a) * a


def cylinder_axes(solid: Solid, min_area: float = 1.0) -> list[dict]:
    """Group cylindrical faces by shared axis line; sum area per group."""
    groups: list[dict] = []
    for f in solid.faces():
        if f.geom_type != GeomType.CYLINDER or f.area < min_area:
            continue
        ax = f.axis_of_rotation
        a = _canon(_vec(ax.direction))
        foot = _foot(_vec(ax.position), a)
        for g in groups:
            if np.linalg.norm(np.cross(g["dir"], a)) < ANG_TOL and \
               np.linalg.norm(g["foot"] - foot) < POS_TOL:
                g["area"] += f.area
                g["radii"].add(round(f.radius, 2))
                break
        else:
            groups.append({"dir": a, "foot": foot, "area": f.area,
                           "radii": {round(f.radius, 2)}})
    groups.sort(key=lambda g: -g["area"])
    return [{"dir": g["dir"].round(5).tolist(), "foot": g["foot"].round(3).tolist(),
             "area": round(g["area"], 1), "radii": sorted(g["radii"])}
            for g in groups]


def sphere_centers(solid: Solid) -> list[dict]:
    out: dict[tuple, dict] = {}
    for f in solid.faces():
        if f.geom_type != GeomType.SPHERE:
            continue
        c = BRepAdaptor_Surface(f.wrapped).Sphere()
        p = c.Location()
        key = (round(p.X(), 2), round(p.Y(), 2), round(p.Z(), 2))
        e = out.setdefault(key, {"center": list(key), "radius": round(c.Radius(), 2), "area": 0.0})
        e["area"] = round(e["area"] + f.area, 1)
    return sorted(out.values(), key=lambda s: -s["area"])
