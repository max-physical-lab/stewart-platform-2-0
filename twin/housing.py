"""The built gearbox housing (cad/arm.step, twin/arm.py) in place of every leg's CAD motor block.

The CAD's motor_block is the gearbox Base (twin/drive.py registers the belt gearbox on it). The printed housing keeps
what the gearbox and the frame fix: its two faces normal to the motor axis A and the output bearing's bore on A; its
holes, counterbores and outer shape are the user's. The file holds one leg's housing; every other leg gets a copy by
the isometry taking that leg's CAD block onto its own, a reflection on the odd legs (their blocks, and so their
printed housings, are mirror images). Each copy must keep both faces along A and a bore on A, or the build refuses
it: a housing exported off its block is re-exported, not shifted here.
"""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from .gearbox import _moved, register
from .hub import FIT_MM, _holes, _span
from .step_parts import Part


def _check(old, new, a_axis, leg: int) -> None:
    a_pt, a_dir = a_axis
    (lo0, hi0), (lo1, hi1) = _span(old, a_pt, a_dir), _span(new, a_pt, a_dir)
    if max(abs(lo1 - lo0), abs(hi1 - hi0)) > FIT_MM:
        raise ValueError(f"leg {leg}: housing faces along A {lo1 - lo0:+.4f} / {hi1 - hi0:+.4f} mm off the CAD block's")

    def miss(foot):
        d = foot - a_pt
        return float(np.linalg.norm(d - (d @ a_dir) * a_dir))

    if min((miss(f) for f, _ in _holes(new, a_dir)), default=np.inf) > FIT_MM:
        raise ValueError(f"leg {leg}: housing has no bore on the motor axis A")


def install(parts: list[Part], catalog: dict, housing: Part) -> list[Part]:
    """Parts with every leg's motor_block replaced by a copy of `housing` (same part id and name; CAD path and body
    are the file's)."""
    names = {pid: e["name"] for pid, e in catalog["parts"].items()}
    by = {names[p.id]: p for p in parts if p.id in names}
    axes = [tuple(np.asarray(v, float) for v in g["A"]) for g in catalog["legs"]]
    cad = [by[f"legs/leg_{i}/drive/motor_block"] for i in range(len(axes))]
    c = housing.solid.center()
    k = min(range(len(cad)), key=lambda i: (cad[i].solid.center() - c).length)
    _check(cad[k].solid, housing.solid, axes[k], k)
    copies = {}
    for i, old in enumerate(cad):
        r, t = register(cad[k].solid, old.solid, axes[k], axes[i])
        new = _moved(housing, r, t, i).solid
        _check(old.solid, new, axes[i], i)
        copies[old.id] = new
    return [
        replace(p, solid=copies[p.id], path=housing.path, body=housing.body) if p.id in copies else p for p in parts
    ]
