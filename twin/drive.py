"""Install the detailed belt gearbox (twin/gearbox.py) on every leg.

Per leg the gearbox Base is registered onto the simplified motor_block
(which stays: it is the same solid), every other gearbox solid is added as
legs/leg_i/drive/gearbox/<role>, and the simplified output envelope
(drive/gearbox) is dropped for the real output pulley.

Groups: the output (pulley + its threaded inserts) joins the crank body;
the motor pulley and the intermediate turn about their own axes at 16× and
4× the crank angle, same sense (open belts) -> catalog legs[i]["drive"].
Only the output collides: everything else sits inside the base and touches
its bearings by design, so a mesh test would only report the bearings.

The output pulley runs on two bearings coaxial with A: 35×47 in the base and
15×24 on the motor-pulley hub (so part of the crank's overhung load reaches
the motor shaft). Their positions along A go into legs[i]["drive"]["supports"].
"""

from __future__ import annotations

import re

import numpy as np

from .catalog import _srgb
from .gearbox import _moved, register
from .mass import solid_props
from .step_parts import Part

GROUP = {
    "motor_pulley": "motor",
    "intermediate": "intermediate",
    "output": "output",
    "m4_threaded_insert": "output",
}  # inserts are pressed into the output hub
KINDS = [
    ("shaft", "axle"),
    ("bearing", "bearing"),
    ("insert", "insert"),
    ("washer", "washer"),
    ("bolt", "bolt"),
    ("screw", "screw"),
    ("nut", "nut"),
    ("distance_ring", "spacer_ring"),
]
METAL = {"axle", "bearing", "insert", "washer", "bolt", "screw", "nut"}


def _kind(role: str, body: str) -> str:
    for key, kind in KINDS:
        if key in role:
            size = re.search(r"(\d+)x(\d+)x(\d+)", body) if kind == "bearing" else None
            return f"bearing_{size[1]}x{size[2]}x{size[3]}" if size else kind
    return role


def _names(gparts: list[Part], spec: dict) -> dict[str, str]:
    """Gearbox part id -> leaf name; duplicates numbered by height."""
    belts = {s["belt"]: f"belt_{k + 1}" for k, s in enumerate(spec["stages"])}
    leaf = {p.id: belts.get(p.id) or _kind(spec["role"][p.id], p.body) for p in gparts}
    out = {}
    for name in set(leaf.values()):
        same = sorted((p for p in gparts if leaf[p.id] == name), key=lambda p: (round(p.solid.center().Z, 3), p.id))
        for n, p in enumerate(same):
            out[p.id] = f"{name}_{n + 1}" if len(same) > 1 else name
    return out


def group_inertia(gparts: list[Part], spec: dict) -> dict:
    """Per rotating group: volume (mm³) and moment about its own axis
    (mm⁵, unit density) — densities are applied by the mechanics model."""
    out = {}
    for g, axis in (("motor", "motor_pulley"), ("intermediate", "intermediate"), ("output", "output")):
        vol = mom = 0.0
        for p in gparts:
            if GROUP.get(spec["role"][p.id]) != g:
                continue
            v, c, inertia = solid_props(p.solid.wrapped)
            d = np.hypot(*(c[:2] - spec["axes"][axis][:2]))
            vol, mom = vol + v, mom + inertia[2, 2] + v * d**2
        out[g] = {"volume_mm3": vol, "I_axis_mm5": mom}
    return out


def _supports(gparts: list[Part], spec: dict) -> list[tuple[str, float]]:
    """Bearings coaxial with the output: (leaf name, axial centre z, gearbox frame)."""
    leaf, out = _names(gparts, spec), []
    for p in gparts:
        c = p.solid.center()
        if (
            leaf[p.id].startswith("bearing")
            and np.hypot(c.X - spec["axes"]["output"][0], c.Y - spec["axes"]["output"][1]) < 0.05
        ):
            out.append((leaf[p.id], c.Z))
    if len(out) != 2:
        raise ValueError(f"expected 2 output bearings, found {out}")
    return sorted(out, key=lambda x: x[1])


def install(parts: list[Part], catalog: dict, gparts: list[Part], spec: dict) -> list[Part]:
    """Parts with the detailed gearboxes in; catalog updated in place."""
    names = {pid: e["name"] for pid, e in catalog["parts"].items()}
    by_name = {names[p.id]: p for p in parts}
    leaf = _names(gparts, spec)
    supports = _supports(gparts, spec)
    up = np.array([0.0, 0.0, 1.0])
    out = list(parts)
    for i, g in enumerate(catalog["legs"]):
        root = f"legs/leg_{i}/drive"
        r, t = register(
            spec["one"]["base"].solid, by_name[f"{root}/motor_block"].solid, (spec["axes"]["output"], up), g["A"]
        )
        old = by_name[f"{root}/gearbox"]
        out.remove(old)
        del catalog["parts"][old.id]
        groups: dict[str, list[str]] = {}
        for p in gparts:
            role = spec["role"][p.id]
            if role == "base":
                continue
            q = _moved(p, r, t, i)
            out.append(q)
            kind = re.sub(r"_\d+$", "", leaf[p.id])
            grp = GROUP.get(role)
            catalog["parts"][q.id] = {
                "name": f"{root}/gearbox/{leaf[p.id]}",
                "color": _srgb(p.color),
                "cad_body": p.body,
                "finish": "metal" if kind in METAL else "matte",
                **({} if grp == "output" else {"collide": False}),
            }
            if grp:
                groups.setdefault(grp, []).append(q.id)
        g["output_ids"] = sorted(groups.pop("output"))
        a_dir = r @ up
        foot = g["A"][0]
        g["drive"] = {
            "mirrored": bool(np.linalg.det(r) < 0),
            "supports": [  # along A from its point
                {"name": n, "s": float((r @ (spec["axes"]["output"] + z * up) + t - foot) @ a_dir)} for n, z in supports
            ],
            "groups": [
                {
                    "name": name,
                    "ids": sorted(groups[name]),
                    "point": r @ spec["axes"][axis] + t,
                    "dir": a_dir,
                    "gain": gain,
                }
                for name, axis, gain in (
                    ("motor", "motor_pulley", spec["ratio"]),
                    ("intermediate", "intermediate", spec["stages"][1]["ratio"]),
                )
            ],
        }
    return out
