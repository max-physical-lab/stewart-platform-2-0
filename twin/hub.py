"""The built crank hub (the crank holder; cad/arm.step, twin/arm.py) in place of the CAD's. The file is the user's
Shapr3D export of one leg's hub in assembly coordinates. It is bolted flush on the output pulley: its gearbox-side
face on the CAD hub's (twin/extension.py seat_hub seats it there first; the export's place along A is reported, not
used); the arm bore (the crank shaft's seat) lands e mm along the motor axis A from the CAD's, which the rest of the
crank chain follows.

Every leg gets a copy by the rotation taking the exported instance's CAD hub
onto that leg's CAD hub: six identical printed parts. The CAD hub is
mirror-symmetric, so its mirror copies on the odd legs are reached by a
rotation too. Each copy must sit where the CAD hub sits on the gearbox: same
gearbox-side face along A, every CAD hole parallel to A (the bolt pattern)
reproduced coaxially. e is measured on each copy, never assumed: the shift
along A of the bore coaxial with that leg's CAD crank shaft.
"""

from __future__ import annotations

from dataclasses import replace
import numpy as np
from build123d import GeomType

from .features import cylinder_axes
from .gearbox import _moved, register
from .step_parts import Part

FIT_MM = 1e-3  # bore axis miss, gearbox-face offset (mm)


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


def _holes(solid, a_dir) -> list[tuple[np.ndarray, float]]:
    """(a point on the axis, radius) of each hole face parallel to A: a
    cylinder whose outward normal points at its axis (fillets and bosses point
    away from theirs)."""
    out = []
    for f in solid.faces():
        if f.geom_type != GeomType.CYLINDER:
            continue
        ax = f.axis_of_rotation
        d = np.array([ax.direction.X, ax.direction.Y, ax.direction.Z])
        if np.linalg.norm(np.cross(d, a_dir)) > 1e-6:
            continue
        foot = np.array([ax.position.X, ax.position.Y, ax.position.Z])
        q = f.position_at(0.5, 0.5)
        n, x = f.normal_at(q), np.array([q.X, q.Y, q.Z]) - foot
        if np.dot([n.X, n.Y, n.Z], x - (x @ d) * d) < 0:
            out.append((foot, f.radius))
    return out


def _pattern(old, new, a_dir, leg: int) -> None:
    """Every hole of old parallel to A (its bolt pattern onto the output
    pulley) has a coaxial hole in new, of any radius (a print clearance or a
    counterbore is a design choice). The gearbox-face check fixes the copy
    along A; this fixes it across A and about A."""

    def miss(f, g):  # distance between two axis lines parallel to A
        d = g - f
        return np.linalg.norm(d - (d @ a_dir) * a_dir)

    ref, mine = _holes(old, a_dir), _holes(new, a_dir)
    if not ref:
        raise ValueError(f"leg {leg}: CAD hub has no hole parallel to A to locate the new hub by")
    for f, r in ref:
        near = min((miss(f, g) for g, _ in mine), default=np.inf)
        if near > FIT_MM:
            raise ValueError(
                f"leg {leg}: CAD hub hole r {r:g} parallel to A has no coaxial hole in the new hub "
                f"(nearest axis {near:.4f} mm): not on the gearbox's bolt pattern"
            )


def _cad_hubs(parts: list[Part], catalog: dict, hub: Part):
    """(the CAD hubs, the motor axes A, the leg whose CAD hub the file's sits on)."""
    names = {pid: entry["name"] for pid, entry in catalog["parts"].items()}
    by = {names[p.id]: p for p in parts if p.id in names}
    axes = [tuple(np.asarray(v, float) for v in g["A"]) for g in catalog["legs"]]
    cad = [by[f"legs/leg_{i}/crank/hub"] for i in range(len(axes))]
    c = hub.solid.center()
    return cad, axes, min(range(len(cad)), key=lambda i: (cad[i].solid.center() - c).length)


def seat_of(parts: list[Part], catalog: dict, hub: Part) -> tuple[float, np.ndarray]:
    """Where the file puts the hub: its gearbox-side face along A above its leg's CAD hub's (mm), and that A."""
    cad, axes, k = _cad_hubs(parts, catalog, hub)
    return _span(hub.solid, *axes[k])[0] - _span(cad[k].solid, *axes[k])[0], axes[k][1]


def install(parts: list[Part], catalog: dict, hub: Part) -> tuple[list[Part], list[float]]:
    """Parts with every leg's CAD hub replaced by a copy of `hub` (same part id, so the catalog keeps its name; CAD
    path and body are the hub file's), and each copy's measured e (mm)."""
    names = {pid: entry["name"] for pid, entry in catalog["parts"].items()}
    by = {names[p.id]: p for p in parts}
    cad, axes, k = _cad_hubs(parts, catalog, hub)
    copies, es = {}, []
    for i, old in enumerate(cad):
        r, t = register(cad[k].solid, old.solid, axes[k], axes[i], proper=True)
        new = _moved(hub, r, t, i).solid
        lo_old, lo_new = _span(old.solid, *axes[i])[0], _span(new, *axes[i])[0]
        if abs(lo_new - lo_old) > FIT_MM:
            raise ValueError(f"leg {i}: new hub's gearbox-side face {lo_new - lo_old:+.4f} mm off the CAD hub's")
        _pattern(old.solid, new, axes[i][1], i)
        shaft = cylinder_axes(by[f"legs/leg_{i}/crank/shaft"].solid)[0]
        es.append(_bore_shift(old.solid, new, shaft, axes[i][1]))
        copies[old.id] = new
    return [replace(p, solid=copies[p.id], path=hub.path, body=hub.body) if p.id in copies else p for p in parts], es
