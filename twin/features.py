"""Analytic surface features of a solid: coaxial cylinder groups.

A revolute joint shows up as a cylinder axis (bearing seat, shaft, bore)
shared by two parts. Values are raw float arrays; round only when writing.
"""

from __future__ import annotations

import numpy as np
from build123d import GeomType, Solid

PARALLEL_TOL = 1e-3  # |cross(a, b)| below this -> same direction
COAXIAL_TOL = 0.05  # mm between axis lines -> same axis


def _vec(v) -> np.ndarray:
    return np.array([v.X, v.Y, v.Z], dtype=float)


def _canon(axis: np.ndarray) -> np.ndarray:
    """Unit axis with a deterministic sign (largest component positive).
    Only for grouping; mechanism-meaningful signs are set in rig.py."""
    a = axis / np.linalg.norm(axis)
    return a if a[np.argmax(np.abs(a))] > 0 else -a


def _foot(p: np.ndarray, a: np.ndarray) -> np.ndarray:
    """Point on the line (through p, unit dir a) closest to the origin."""
    return p - np.dot(p, a) * a


def cylinder_of(f) -> tuple:
    """(axis, radius) of a cylindrical face."""
    ax, r = f.axis_of_rotation, f.radius
    if ax is None or r is None:
        raise ValueError("cylindrical face without an axis or radius")
    return ax, r


def cylinder_axes(solid: Solid, min_area: float = 1.0) -> list[dict]:
    """Group cylindrical faces by shared axis line, largest total area first.
    Each group: {"dir": unit ndarray, "foot": ndarray, "area", "radii"}."""
    groups: list[dict] = []
    for f in solid.faces():
        if f.geom_type != GeomType.CYLINDER or f.area < min_area:
            continue
        ax, r = cylinder_of(f)
        a = _canon(_vec(ax.direction))
        foot = _foot(_vec(ax.position), a)
        for g in groups:
            if np.linalg.norm(np.cross(g["dir"], a)) < PARALLEL_TOL and \
               np.linalg.norm(g["foot"] - foot) < COAXIAL_TOL:
                g["area"] += f.area
                g["radii"].add(round(r, 3))
                break
        else:
            groups.append({"dir": a, "foot": foot, "area": f.area,
                           "radii": {round(r, 3)}})
    groups.sort(key=lambda g: -g["area"])
    for g in groups:
        g["radii"] = sorted(g["radii"])
    return groups
