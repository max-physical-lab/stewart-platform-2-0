"""twin/materials.json, the one reader: every physics model weighs the moving
parts by catalog finish through here (twin/mass.py for MuJoCo, twin/massmodel.py
for the rigid model). No OCCT import: the design workers load it in a fresh
process each (twin.mass pulls OCP in, ~6 s). The file is read on first use,
not at import: a kernel module's import closure reads no file (tests/test_jitcache_guard.py).
"""

from __future__ import annotations

import json
from functools import cache
from pathlib import Path

PATH = Path(__file__).resolve().parent / "materials.json"


@cache
def materials() -> dict:
    """The parsed materials.json (read once)."""
    return json.loads(PATH.read_text())


@cache
def densities() -> dict:
    """g/cm³ by catalog finish: matte = print × fill, the rest as the file says."""
    m = materials()
    return {"matte": m["print"]["density"] * m["print"]["fill"], **m["density"]}


def density(finish: str) -> float:
    """g/cm³ of a part by its catalog finish."""
    table = densities()
    if finish not in table:
        raise ValueError(f"no density for finish {finish!r}")
    return table[finish]
