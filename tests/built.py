"""The build products a test reads, read when a test asks (cached), not when its file is imported: a checkout without
assets then fails at the test, with what to run, instead of at collection (which takes down the whole file).
A missing product fails the test, never skips it (docs/pitfalls.md#missing-product): a skip reads green without the assertions."""

import json
from functools import cache
from pathlib import Path

import numpy as np
import pytest

from space.scene import ASSETS

# The command that makes each product, named when it is missing; any other product comes from `npm run assets`.
MADE_BY = {
    "model.glb": "npm run build",
    "stewart.xml": "npm run build",
    "motion_space.json": "npm run space",
    "servo.json": "npm run servo",
    "clearance.npz": "npm run clearance",
    "joint_limits.json": "npm run limits",
}


def _built(name: str, by: str | None = None) -> Path:
    path = ASSETS / name
    if not path.is_file():
        pytest.fail(f"{path} missing: run `{by or MADE_BY.get(name, 'npm run assets')}` first")
    return path


def _json(name: str) -> dict:
    return json.loads(_built(name).read_text())


@cache
def rig() -> dict:
    return _json("rig.json")


@cache
def home() -> np.ndarray:
    """The motion space's home pose (mm, deg): motion_space.json."""
    return np.array(_json("motion_space.json")["home"]["pose"], float)


@cache
def servo() -> tuple[dict, dict]:
    """plant/servo.py's load(): (fitted params, fixed bench values) from servo.json (`npm run servo`)."""
    from plant.servo import load

    _built("servo.json")
    return load()

