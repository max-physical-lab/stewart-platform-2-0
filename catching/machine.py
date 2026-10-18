"""The machine's catching limits from the model (rig.json, servo.json, motion_space.json).

- Heave speed cap V(z): every crank at the K8 motor speed (1500 RPM: above
  it the drive's speed loop limit-cycles ±20–25 %, docs/hardware/servo42d-model.md)
  through the 16:1 gearbox, divided by the steepest leg's |dq/dz| (IK
  Jacobian, balance/kin.py). Stroke: the z the IK closes and R1 allows.
- Normal speed along a tilted plate normal: the same cap for a twist of the
  plate along its own normal.
- Tilt cone at home and the stroke from motion_space.json.
Units: mm, deg, s.
"""

from __future__ import annotations

import json
import math
from functools import lru_cache
from pathlib import Path

import numpy as np

from balance.kin import CrankIK

ASSETS = Path(__file__).resolve().parent.parent / "web" / "assets"
RPM_K8 = 1500.0  # motor RPM: smooth-speed ceiling (K8)
Z_GRID = np.arange(-20.0, 93.0, 2.5)


@lru_cache(maxsize=1)
def assets() -> tuple[dict, dict]:
    return (json.loads((ASSETS / "rig.json").read_text()), json.loads((ASSETS / "motion_space.json").read_text()))


def crank_rate(rpm: float = RPM_K8) -> float:
    rig, _ = assets()
    return rpm * 2 * math.pi / 60 / rig["gearbox"]["ratio"]  # rad/s at the crank


def speed_cap(pose, direction, rpm: float = RPM_K8) -> float:
    """Largest plate speed (mm/s) along a unit 6-vector `direction` (mm, deg
    per unit) at `pose`: every crank within its rate."""
    rig, _ = assets()
    ik = CrankIK(rig)
    J = ik.jacobian(np.asarray(pose, float))  # rad per pose unit
    rate = np.abs(J @ np.asarray(direction, float)).max()
    return crank_rate(rpm) / rate


@lru_cache(maxsize=4)
def heave_table(rpm: float = RPM_K8) -> tuple[np.ndarray, np.ndarray]:
    """(z grid, V(z) mm/s) at the center, level."""
    return Z_GRID, np.array([speed_cap([0, 0, z, 0, 0, 0], [0, 0, 1, 0, 0, 0], rpm) for z in Z_GRID])


def heave_cap(z, rpm: float = RPM_K8) -> np.ndarray:
    zg, v = heave_table(rpm)
    return np.interp(z, zg, v, left=0.0, right=0.0)


def normal_cap(tilt_deg: float, z: float = 30.0, rpm: float = RPM_K8) -> float:
    """Speed (mm/s) along the plate normal of a plate pitched by tilt about y
    at (0, 0, z); 0 where the IK does not close."""
    th = math.radians(tilt_deg)
    try:
        return speed_cap([0, 0, z, 0, tilt_deg, 0], [math.sin(th), 0, math.cos(th), 0, 0, 0], rpm)
    except ValueError:
        return 0.0


def tangential_cap(z: float = 30.0, rpm: float = RPM_K8) -> float:
    """Sideways (x) plate speed cap, mm/s, level at (0, 0, z)."""
    return speed_cap([0, 0, z, 0, 0, 0], [1, 0, 0, 0, 0, 0], rpm)


def tilt_cone() -> dict:
    """Home pose, its tilt cone (deg, motion_space.json home.cone) and each
    ball's certified balance cap; the stroke extents (z min, max)."""
    _, ms = assets()
    z = next(e for e in ms["extents"] if e["by"]["min"] == "-z")
    return {"home": ms["home"]["pose"], "cone": ms["home"]["cone"],
            "balance_cap": {b: v["cap"] for b, v in ms["home"]["balance"]["balls"].items()},
            "z": [z["min"], z["max"]],
            "tilt": {e["by"]["min"].lstrip("-"): [e["min"], e["max"]] for e in ms["extents"]
                     if e["by"]["min"] in ("-roll", "-pitch")}}
