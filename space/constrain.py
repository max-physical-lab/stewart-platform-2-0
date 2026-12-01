"""Motion-space limits into the MuJoCo model: web/assets/stewart.xml in place.

Run by `npm run space`, after python -m space space:
- a joint `range` wherever joint_limits.json's swept table closes a side
  (R1 one side, R2 both; A, Rc, Rr and R3 are free); a free side is ±π,
  the sweep's span. Units: qpos = space/kin.py's q (twin/mjcf.py: every leg
  joint is a joint of the model), so the table's q is the range as it is.
- each crank servo's `ctrlrange`: motion_space.json's crank envelope;
- <custom><text name="motion_space" data=signature>: what they come from
  (tests/test_constrain.py checks it against motion_space.json).
The partner ranges (two joints together) and every collision stay at the
command level (space/runtime.py, for the host's gate). What stops uncommanded
motion (a released platform) besides the ranges is the contact proxies
(each against every other, twin/proxies.py), checked by evals/contacts.py,
the last step of `npm run space`.
The model is compiled and its loops checked (twin/mjcf.check) before the
file is replaced.

    uv run python -m space.constrain
"""

from __future__ import annotations

import json
import math
import xml.etree.ElementTree as ET
from pathlib import Path

from twin.mjcf import CHAIN, check
from core.angle import DEG
from core import durable

ASSETS = Path(__file__).resolve().parent.parent / "web" / "assets"
# A range is the clamps meeting, rigid at this scale: MuJoCo's default limit
# (solref 0.02) let a crank servo push R1 1.8° past it; time constant ≥ 2 timesteps.
LIMIT_SOLREF = "0.002 1"


def _side(row: dict, key: str, free: float) -> float:
    return row[key]["q"] * DEG if row.get(key) else free


def constrain(xml: str, limits: dict, space: dict) -> str:
    """MJCF text with the ranges, ctrlranges and signature set (idempotent)."""
    root = ET.fromstring(xml)
    joints = {j.get("name"): j for j in root.iter("joint")}
    for leg, rows in enumerate(limits["table"]):
        for _, k in CHAIN:
            row = rows[k]
            j = joints[f"{row['joint']}{leg}"]
            if row.get("min") or row.get("max"):
                j.set("limited", "true")
                j.set("range", f"{_side(row, 'min', -math.pi):.12g} {_side(row, 'max', math.pi):.12g}")
                j.set("solreflimit", LIMIT_SOLREF)
            else:
                for k in ("limited", "range", "solreflimit"):
                    j.attrib.pop(k, None)
    for a in root.iter("position"):
        name = a.get("name")
        assert name is not None
        leg = int(name.removeprefix("crank"))
        c = space["crank"][leg]
        a.set("ctrllimited", "true")
        a.set("ctrlrange", f"{c['min'] * DEG:.12g} {c['max'] * DEG:.12g}")
    custom = root.find("custom")
    if custom is None:
        custom = ET.SubElement(root, "custom")
    for t in custom.findall("text"):
        if t.get("name") == "motion_space":
            custom.remove(t)
    ET.SubElement(custom, "text", name="motion_space", data=space["signature"])
    ET.indent(root)
    return ET.tostring(root, encoding="unicode")


def main() -> None:
    path = ASSETS / "stewart.xml"
    limits = json.loads((ASSETS / "joint_limits.json").read_text())
    space = json.loads((ASSETS / "motion_space.json").read_text())
    from space.signature import assets_signature

    if (now := assets_signature(ASSETS)) != space["signature"]:  # a stale file would be written into the model as current
        raise SystemExit(f"motion_space.json ({space['signature']}) is not the motion space the assets define now ({now}): "
                         f"run python -m space space first")
    tmp = path.with_name("stewart.constrained.xml")  # same directory: meshdir resolves
    tmp.write_text(constrain(path.read_text(), limits, space))  # a candidate: checked before it replaces anything
    try:
        check(tmp)
    except Exception:
        tmp.unlink()
        raise
    durable.replace_path(tmp, path, fullsync=False)
    ranged = sum(j.get("limited") == "true" for j in ET.parse(path).getroot().iter("joint"))
    print(f"stewart.xml: {ranged} joint ranges, crank ctrlrange, motion space {space['signature']}")


if __name__ == "__main__":
    main()
