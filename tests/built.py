"""The build products a test reads, read when a test asks (cached), not when its file is imported: a checkout without
assets then fails at the test, with what to run, instead of at collection (which takes down the whole file)."""

import json
from functools import cache
from pathlib import Path

import numpy as np
import pytest

from space.scene import ASSETS


def _json(name: str) -> dict:
    path = ASSETS / name
    if not path.is_file():
        raise FileNotFoundError(f"{path} is not built: `npm run assets` (`npm run space` for motion_space.json)")
    return json.loads(path.read_text())


def _built(name: str, by: str | None = None) -> Path:
    path = ASSETS / name
    if not path.exists():
        by = by or ("npm run build" if name in ("model.glb", "stewart.xml") else "npm run assets")
        pytest.fail(f"{path} missing: run `{by}` first")
    return path


@cache
def rig() -> dict:
    return _json("rig.json")


@cache
def home() -> np.ndarray:
    """The motion space's home pose (mm, deg): motion_space.json."""
    return np.array(_json("motion_space.json")["home"]["pose"], float)


@cache
def servo() -> tuple[dict, dict]:
    """balance/servo.py's load(): (fitted params, fixed bench values) from servo.json (`npm run servo`)."""
    from balance.servo import load

    if not (ASSETS / "servo.json").is_file():
        raise FileNotFoundError(f"{ASSETS / 'servo.json'} is not built: `npm run servo`")
    return load()


@cache
def _dynamics():
    from host.dynamics import Dynamics

    return Dynamics(rig())


SAG_TOL = 0.01  # mm, deg: where the plant rests vs the model's static sag (host/dynamics.py sag: 1-2 % of it, 0.0886 mm z at home)


def held(pose) -> np.ndarray:
    """Where gravity holds the platform commanded to `pose` (mm, deg): the pose and the model's static sag (host/dynamics.py sag: each
    crank off by g/K through Jq; 0.0886 mm down at home on the 108.6 mm crank). A held pose is compared with it to SAG_TOL."""
    pose = np.asarray(pose, float)
    return pose + _dynamics().sag(pose)
