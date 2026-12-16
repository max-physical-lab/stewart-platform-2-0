"""Built-hardware overrides of the crank (cad/hardware.json), both stand-ins for the user's re-exported STEP.

"crank_len" (mm: pivot -> lower joint) and "crank_rest_deg" (the crank angle of pose 0, degrees above the CAD's).

The crank is the hub plus a plain Ø shaft (crank/shaft) carrying the sleeve and the lower U-joint. When the real
crank is longer than the CAD's, the shaft grows by d at its outer end and everything downstream of it (sleeve, crank
yoke, rod, rod yoke, fork, mount) slides d outward along the crank. The mounts are bolted to the plate afterwards
(rig.py), so home is re-solved there, as for the extension e (twin/extension.py).

crank_rest_deg turns every crank chain rigidly about its motor axis A, so pose 0 (q = 0, the coordinates' origin and
the IK branch's reference) is the crank that many degrees up: with the 108.6 mm crank pose 0 at the CAD angle (horizontal)
is past R1's limit (-28.4 deg against -25.66), so the whole motion space would start outside itself. The firmware's q is
relative to this pose 0 (host/cal/calib.py zero and turns are measured against it).

Never a second truth: once the STEP's own crank is this long, the build refuses crank_len (delete the file).
"""

from __future__ import annotations

import json
from dataclasses import replace
from pathlib import Path

import numpy as np
from build123d import Plane, Solid

from OCP.BRepBuilderAPI import BRepBuilderAPI_Transform
from OCP.TopoDS import TopoDS
from OCP.gp import gp_Ax1, gp_Dir, gp_Pnt, gp_Trsf

from .extension import _translated
from .features import cylinder_axes
from .rig import BODIES, leg_rig
from .step_parts import Part

TOL_MM = 0.01  # the STEP's crank already is the override's length
SHAFT_VOLUME_TOL = 0.03  # the shaft must be a plain cylinder: volume within 3 % of pi r^2 L


def load(path: Path) -> tuple[float | None, float]:
    """The file's (crank_len mm or None, crank_rest_deg); (None, 0) without the file."""
    if not path.exists():
        return None, 0.0
    doc = json.loads(path.read_text())
    v, rest = doc.get("crank_len"), doc.get("crank_rest_deg", 0.0)
    if v is not None and not (isinstance(v, (int, float)) and v > 0):
        raise ValueError(f"{path.name}: crank_len must be a positive number of mm, got {v!r}")
    if not (isinstance(rest, (int, float)) and abs(rest) < 90):
        raise ValueError(f"{path.name}: crank_rest_deg must be within +-90 degrees, got {rest!r}")
    return (None if v is None else float(v)), float(rest)


def _longer_shaft(shaft: Part, axis: np.ndarray, d: float) -> Solid:
    """The shaft's cylinder with d more at its outer end (axis points outward)."""
    g = max(cylinder_axes(shaft.solid), key=lambda g: g["area"])
    r = max(g["radii"])
    pts = np.array([[v.X, v.Y, v.Z] for v in shaft.solid.vertices()])
    s = pts @ axis
    s0, s1 = float(s.min()), float(s.max())
    if abs(shaft.solid.volume - np.pi * r * r * (s1 - s0)) > SHAFT_VOLUME_TOL * shaft.solid.volume:
        raise ValueError("crank/shaft is not a plain cylinder: the override cannot lengthen it")
    foot = g["foot"] + axis * (s0 - g["foot"] @ axis)
    return Solid.make_cylinder(r, s1 - s0 + d, Plane(origin=tuple(map(float, foot)), z_dir=tuple(map(float, axis))))


def lengthen(parts: list[Part], catalog: dict, target: float) -> list[Part]:
    """Parts with every crank lengthened to `target` mm."""
    names = {pid: e["name"] for pid, e in catalog["parts"].items()}
    by_name = {names[p.id]: p for p in parts}
    out = list(parts)
    for i, g in enumerate(catalog["legs"]):
        root = f"legs/leg_{i}"
        info = leg_rig(by_name, root, g["A"])
        d = target - info["crank_len"]
        if abs(d) < TOL_MM:
            raise ValueError(
                f"leg {i}: the CAD's crank is already {info['crank_len']:.3f} mm: delete cad/hardware.json"
            )
        if d < 0:
            raise ValueError(f"leg {i}: crank_len {target} mm is shorter than the CAD's {info['crank_len']:.3f} mm")
        axis = (np.asarray(info["lower"]) - np.asarray(info["pivot"])) / info["crank_len"]
        keep = {f"{root}/crank/hub", f"{root}/crank/extension"}
        chain = tuple(f"{root}/{b}/" for b in BODIES)
        shaft_name = f"{root}/crank/shaft"
        out = [
            replace(p, solid=_longer_shaft(p, axis, d))
            if names[p.id] == shaft_name
            else replace(p, solid=_translated(p.solid, axis * d))
            if names[p.id].startswith(chain) and names[p.id] not in keep
            else p
            for p in out
        ]
    return out


def _rotated(solid: Solid, pt: np.ndarray, axis: np.ndarray, deg: float) -> Solid:
    """Copy turned `deg` about the line (pt, axis), baked into the geometry (as extension._translated)."""
    tr = gp_Trsf()
    tr.SetRotation(gp_Ax1(gp_Pnt(*map(float, pt)), gp_Dir(*map(float, axis))), np.radians(deg))
    return Solid(TopoDS.Solid(BRepBuilderAPI_Transform(solid.wrapped, tr, True).Shape()))


def raise_rest(parts: list[Part], catalog: dict, deg: float) -> list[Part]:
    """Parts with every crank chain turned about its A so that the crank stands `deg` above the CAD's angle."""
    names = {pid: e["name"] for pid, e in catalog["parts"].items()}
    by_name = {names[p.id]: p for p in parts}
    out = list(parts)
    for i, g in enumerate(catalog["legs"]):
        root = f"legs/leg_{i}"
        info = leg_rig(by_name, root, g["A"])
        a_pt, a_dir = (np.asarray(v, float) for v in g["A"])
        up = np.sign(
            np.cross(a_dir, np.asarray(info["lower"]) - np.asarray(info["pivot"]))[2]
        )  # turning +about A: up or down
        if up == 0:
            raise ValueError(f"leg {i}: the crank is vertical at the CAD angle; no up to raise it towards")
        chain = tuple(
            f"{root}/{b}/" for b in BODIES
        )  # the hub too: its clamp holds the shaft, they turn as one (lengthen leaves it: it sits on A)
        out = [
            replace(p, solid=_rotated(p.solid, a_pt, a_dir, up * deg)) if names[p.id].startswith(chain) else p
            for p in out
        ]
    return out
