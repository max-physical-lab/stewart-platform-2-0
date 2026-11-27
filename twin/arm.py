"""The built arm parts (cad/arm.step): the user's Shapr3D export of physical parts, each in assembly coordinates on
one leg (the product "Arm Assembly"). A solid replaces the CAD part it sits on, found by where it is: the part of
ROLES, any leg, sharing most volume with it. The build copies it onto every leg (twin/hub.py, twin/housing.py).

Every solid must replace one CAD part, at least half its own volume inside it, and no role twice: a file that adds
something else, or two versions of one part, is refused rather than guessed at.
"""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

from OCP.BRepAlgoAPI import BRepAlgoAPI_Common
from OCP.BRepGProp import BRepGProp
from OCP.GProp import GProp_GProps

from .step_parts import Part, load_parts

ROLES = ("crank/hub", "drive/motor_block")  # leg-relative names in the catalog
SHARED = 0.5  # the least fraction of a solid's volume inside the CAD part it replaces


def _shared(a: Part, b: Part) -> float:
    """Volume (mm3) common to two solids."""
    g = GProp_GProps()
    BRepGProp.VolumeProperties_s(BRepAlgoAPI_Common(a.solid.wrapped, b.solid.wrapped).Shape(), g)
    return g.Mass()


def load(step: Path, parts: list[Part], catalog: dict) -> dict[str, Part]:
    """role -> the file's solid for it (its CAD path rooted at the file's name)."""
    names = {pid: e["name"] for pid, e in catalog["parts"].items()}
    by = {names[p.id]: p for p in parts if p.id in names}
    cad = [(role, by[f"legs/leg_{i}/{role}"]) for role in ROLES for i in range(len(catalog["legs"]))]
    out: dict[str, Part] = {}
    for p in load_parts(step):
        c = p.solid.center()
        near = sorted(cad, key=lambda rq: (rq[1].solid.center() - c).length)[:3]  # the overlap test is a boolean
        role, shared = max(((r, _shared(p, q)) for r, q in near), key=lambda x: x[1])
        if shared < SHARED * p.solid.volume:
            raise ValueError(f"{step.name}: '{p.body}' ({p.solid.volume:.0f} mm3) sits on no CAD part of {ROLES} "
                             f"(best {role}: {shared:.0f} mm3 shared)")
        if role in out:
            raise ValueError(f"{step.name}: two solids for {role} ('{out[role].body}', '{p.body}')")
        out[role] = replace(p, path=(step.name, *p.path[1:]))
    return out
