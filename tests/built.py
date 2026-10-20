"""The build products a test reads, read when a test asks (cached), not when its file is imported: a checkout without
assets then fails at the test, with what to run, instead of at collection (which takes down the whole file)."""

import json
from functools import cache
from pathlib import Path

import numpy as np

ASSETS = Path(__file__).resolve().parent.parent / "web" / "assets"


def _json(name: str) -> dict:
    path = ASSETS / name
    if not path.is_file():
        raise FileNotFoundError(f"{path} is not built: `npm run assets` (`npm run space` for motion_space.json)")
    return json.loads(path.read_text())


@cache
def rig() -> dict:
    return _json("rig.json")


@cache
def home() -> np.ndarray:
    """The motion space's home pose (mm, deg): motion_space.json."""
    return np.array(_json("motion_space.json")["home"]["pose"], float)
