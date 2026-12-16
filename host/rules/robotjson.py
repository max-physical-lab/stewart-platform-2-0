"""rig JSON read as an hwc.robot/1 document: what hello's `robot_hash`, `joints` and `q_home` are about, and what
`hwc.wire.check` checks the frames against. The Python twin of hwc/web/shared/kin/rigv1.js `fromRigV1` (the page draws from
the same reading): this machine's rig JSON is not regenerated as a robot JSON; it is adapted.

    rig.frame                  -> scenes.default.static
    rig.platform               -> the root body "base" (attach "base"), kin.base.kind "euler6" (center, and zero_placement as kin.base.home)
    rig.legs[i].joints[k]      -> one body per rig.bodies[k], a chain from a root with attach "world"; its joint is q index
                                  i * len(rig.bodies) + k (leg-major), named <joint><i> in lower case: a0 rc0 r10 rr0 r20 r30 a1 …
    rig.legs[i].drive.groups   -> kin.mimics, gain x the leg's first joint

The joints' home is 0: the rig is drawn at its reference configuration (meshes in world coordinates at q = 0). `source_hash`
is the sha256 of the rig's canonical JSON."""

from __future__ import annotations

import hashlib
from typing import Any

from hwc.robot import canonical
from hwc.robot import robot_hash as _hash

from core.rig import zero_placement_of

ID = "stewart-platform-2-0"
SCENE = "default"
HOME_VIEW = [-60, 25, 900, [0, 0, 60]]


def robot_of(rig: dict[str, Any]) -> dict[str, Any]:
    n = len(rig["bodies"])
    joints: list[dict[str, Any]] = []
    bodies: list[dict[str, Any]] = [
        {"name": "base", "parent": -1, "attach": "base", "joint": None, "ids": list(rig["platform"]["ids"])}
    ]
    mimics: list[dict[str, Any]] = []
    for i, leg in enumerate(rig["legs"]):
        for k, j in enumerate(leg["joints"]):
            index = i * n + k
            joints.append(
                {
                    "name": f"{(j.get('name') or f'j{k}').lower()}{i}",
                    "index": index,
                    "type": "hinge",
                    "range": None,
                    "qpos0": 0,
                    "home": 0,
                    "actuator": None,
                }
            )
            body: dict[str, Any] = {
                "name": f"{rig['bodies'][k]}_{i}",
                "parent": -1 if k == 0 else len(bodies) - 1,
                "joint": {"index": index, "point": j["point"], "dir": j["dir"]},
                "ids": list(leg["bodies"][rig["bodies"][k]]),
            }
            if k == 0:
                body["attach"] = "world"
            bodies.append(body)
        for g in leg.get("drive", {}).get("groups", []):
            mimics.append({"ids": list(g["ids"]), "point": g["point"], "dir": g["dir"], "gain": g["gain"], "of": i * n})
    home = zero_placement_of(rig)
    flat = [x for row in home["R"] for x in row]
    return {
        "schema": "hwc.robot/1",
        "id": ID,
        "source_hash": hashlib.sha256(canonical(rig).encode()).hexdigest(),
        "joints": joints,
        "kin": {
            "base": {
                "kind": "euler6",
                "body": "base",
                "qpos0": {"R": [1, 0, 0, 0, 1, 0, 0, 0, 1], "t": [0, 0, 0]},
                "home": {"R": flat, "t": home["t"]},
                "center": rig["platform"]["center"],
            },
            "bodies": bodies,
            "mimics": mimics,
        },
        "scenes": {SCENE: {"static": list(rig["frame"])}},
        "views": {"home": HOME_VIEW},
    }


def robot_hash(rig: dict[str, Any]) -> str:
    return _hash(robot_of(rig))
