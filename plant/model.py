"""The plant's MuJoCo models, as specs: the one place that says what the physics model is (plant/plant.py loads it compiled, through
plant/mjb.py). `inputs` is everything the specs depend on besides the assets and this code: plain JSON, so a model is named by it.

    physics: stewart XML (web/assets) with the drives fitted (hw/servo.py: motors on the shaft, the rotor and belts as armature, the
             gearbox's hold friction), the identified legs laid in when `rig` is given (plant/identified.py), the ball and the world it
             can hit (plant/ballbody.py, plant/ballworld.py), the weight's body (plant/loads.py); without the visual meshes
    visual:  those meshes alone, on the same bodies and joints (plant/visual.py `split`): what the camera's sightline casts against
    lowest:  the world body's lowest point in the full model (plant/visual.py `world_lowest`): where the table goes

`python -m plant.model <out>` reads `inputs` (JSON) on stdin and writes <out>.mjb, <out>.vis.mjb (when there is a visual model) and
<out>.json ({"lowest": ...}): plant/mjb.py runs it in a process of its own, so the compile's transient memory (~1.5 GB of decoded
meshes, ~320 MB of it kept by malloc after the spec is freed: 12-06) never lands in a long-lived process."""

from __future__ import annotations

import dataclasses
import json
import os
import sys
from pathlib import Path

import mujoco
import numpy as np

from hw.ball import Ball
from hw.params import HOLD_SOLIMP, HOLD_SOLREF


def inputs(xml: Path, dt: float, drive: dict, ball: Ball | None, rig: dict | None) -> dict:
    """What the specs depend on (besides the assets and this code), as plain JSON."""
    return {
        "xml": str(Path(xml).resolve()),
        "dt": float(dt),
        "drive": {k: float(drive[k]) for k in ("inertia", "efficiency", "ratio")},
        "ball": None if ball is None else dataclasses.asdict(ball),
        "rig": None if rig is None else json.loads(json.dumps(rig, default=_plain)),
    }


def _plain(o):
    if isinstance(o, np.ndarray):
        return o.tolist()
    if isinstance(o, np.generic):
        return o.item()
    raise TypeError(f"not JSON: {type(o).__name__}")


def specs(i: dict) -> tuple[mujoco.MjSpec, mujoco.MjSpec | None]:
    """(physics, visual) specs for `inputs` (visual: None when the XML has no visual meshes)."""
    from plant.ballbody import add_ball  # lazy: plant/plant.py's import graph, not this module's importers'
    from plant.ballworld import add_world
    from plant.identified import overlay
    from plant.loads import add_load
    from plant.visual import split

    spec = mujoco.MjSpec.from_file(i["xml"])
    spec.option.timestep = i["dt"]
    spec.option.cone = mujoco.mjtCone.mjCONE_ELLIPTIC  # rolling contact: no pyramid bias
    d = i["drive"]
    for j in spec.joints:
        j.damping = np.zeros_like(j.damping)
        if j.name.startswith("A"):
            j.armature, j.solref_friction, j.solimp_friction = d["inertia"], HOLD_SOLREF, HOLD_SOLIMP  # (frictionloss: per step, released drives only)
    for a in spec.actuators:
        a.set_to_motor()
        a.ctrllimited = mujoco.mjtLimited.mjLIMITED_FALSE
        a.gear[0] = d["efficiency"] * d["ratio"]
    if i["rig"] is not None:
        overlay(spec, i["rig"])  # the identified legs' bodies, joints and bolt sites (before the CAD's visuals are split off)
    if i["ball"] is not None:
        add_ball(spec, Ball(**i["ball"]))
        add_world(spec)  # the parts and the table it can hit
    add_load(spec)
    vis = split(spec)  # the CAD's shapes: the camera's alone, a model of their own
    return spec, vis


def build(i: dict, out: str) -> None:
    """Compile `inputs` and write out.mjb, out.vis.mjb, out.json (the json last: it marks a complete set)."""
    from plant.visual import world_lowest

    mujoco.mj_setCacheCapacity(mujoco.mj_getCache(), 0)  # MuJoCo's process-wide copy of every decoded mesh: this process compiles once
    spec, vis = specs(i)
    mujoco.mj_saveModel(spec.compile(), out + ".mjb", None)
    if vis is not None:
        mujoco.mj_saveModel(vis.compile(), out + ".vis.mjb", None)
    meta = {"lowest": world_lowest(Path(i["xml"])) if vis is not None else None}
    tmp = out + ".json.tmp"
    Path(tmp).write_text(json.dumps(meta))
    os.replace(tmp, out + ".json")


if __name__ == "__main__":
    build(json.loads(sys.stdin.read()), sys.argv[1])
