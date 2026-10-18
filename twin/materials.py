"""twin/materials.json, the one reader: every physics model weighs the moving
parts by catalog finish through here (twin/mass.py for MuJoCo, mech/model.py
for the rigid model). No OCCT import: the design workers load it in a fresh
process each (twin.mass pulls OCP in, ~6 s).
"""

from __future__ import annotations

import json
from pathlib import Path

PATH = Path(__file__).resolve().parent / "materials.json"
MATERIALS = json.loads(PATH.read_text())
DENSITY = {"matte": MATERIALS["print"]["density"] * MATERIALS["print"]["fill"],  # g/cm³ by finish
           **MATERIALS["density"]}


def density(finish: str) -> float:
    """g/cm³ of a part by its catalog finish."""
    if finish not in DENSITY:
        raise ValueError(f"no density for finish {finish!r}")
    return DENSITY[finish]
