"""The machine's catching limits from the model (rig.json, servo.json, motion_space.json).

- Heave speed cap V(z): every crank at SPEED_SHARE of the host's motor-speed cap
  (balance/servo.py RPM_MAX, 2500 RPM, the F5 speed field: K8's limit-cycle onset
  scaled to the 24 V supply, less 5 %; balance/servo.py rpm_cap) through the 16:1 gearbox, divided by the steepest leg's |dq/dz| (IK
  Jacobian, balance/kin.py), over motion_space.json's z extent (the R1
  floor at the center, z ≈ −20.3, is the planners' own Z_MIN).
- Normal speed: the same cap for a translation along a tilted plate's normal.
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
from host.machine import RPM_MAX

ASSETS = Path(__file__).resolve().parent.parent / "web" / "assets"
SPEED_SHARE = 0.8  # of the F5 speed field (the host's cap) a plan may use; the rest is the drives' catch-up
# (planned at the field itself, the live drives sat at 100 % load through a dock, 4.65 mm behind, the plate
# skewed 2 mm, 0.7°): host/plan.py keeps the same share of the torque ceiling
RPM = SPEED_SHARE * RPM_MAX  # motor RPM the planners stay under
Z_STEP = 2.5  # mm: heave table spacing
AXES = ("x", "y", "z", "roll", "pitch", "yaw")  # motion_space.json extents, by index


@lru_cache(maxsize=1)
def assets() -> tuple[dict, dict]:
    return (json.loads((ASSETS / "rig.json").read_text()), json.loads((ASSETS / "motion_space.json").read_text()))


def home_z() -> float:
    """mm: home's pose z (motion_space.json home.pose): where the balancer holds the plate and the
    caps below are read by default."""
    return float(assets()[1]["home"]["pose"][2])


def crank_rate(rpm: float = RPM) -> float:
    rig, _ = assets()
    return rpm * 2 * math.pi / 60 / rig["gearbox"]["ratio"]  # rad/s at the crank


@lru_cache(maxsize=1)
def ik() -> CrankIK:
    return CrankIK(assets()[0])


def extent(axis: str) -> tuple[float, float]:
    e = assets()[1]["extents"][AXES.index(axis)]
    return e["min"], e["max"]


def speed_cap(pose, direction, rpm: float = RPM) -> float:
    """Largest plate speed (mm/s) along a unit 6-vector `direction` (mm, deg
    per unit) at `pose`: every crank within its rate."""
    J = ik().jacobian(np.asarray(pose, float))  # rad per pose unit
    rate = np.abs(J @ np.asarray(direction, float)).max()
    return crank_rate(rpm) / rate


@lru_cache(maxsize=4)
def heave_table(rpm: float = RPM) -> tuple[np.ndarray, np.ndarray]:
    """(z grid, V(z) mm/s) at the center, level, over the motion space's z
    extent (0 where the IK does not close)."""
    lo, hi = extent("z")
    zg = np.arange(np.ceil(lo / Z_STEP) * Z_STEP, hi, Z_STEP)

    def cap(z):
        try:
            return speed_cap([0, 0, z, 0, 0, 0], [0, 0, 1, 0, 0, 0], rpm)
        except ValueError:
            return 0.0

    return zg, np.array([cap(z) for z in zg])


def heave_cap(z, rpm: float = RPM) -> np.ndarray:
    zg, v = heave_table(rpm)
    return np.interp(z, zg, v, left=0.0, right=0.0)


def normal_cap(tilt_deg: float, z: float | None = None, rpm: float = RPM) -> float:
    """Speed (mm/s) along the plate normal of a plate pitched by tilt about y
    at (0, 0, z) (default home's); 0 where the IK does not close."""
    z = home_z() if z is None else z
    th = math.radians(tilt_deg)
    try:
        return speed_cap([0, 0, z, 0, tilt_deg, 0], [math.sin(th), 0, math.cos(th), 0, 0, 0], rpm)
    except ValueError:
        return 0.0


def tangential_cap(z: float | None = None, rpm: float = RPM) -> float:
    """Sideways (x) plate speed cap, mm/s, level at (0, 0, z) (default home's)."""
    z = home_z() if z is None else z
    return speed_cap([0, 0, z, 0, 0, 0], [1, 0, 0, 0, 0, 0], rpm)


def tilt_cone() -> dict:
    """Home pose, its tilt cone (deg, motion_space.json home.cone) and each
    ball's certified balance cap; the stroke extents (z min, max)."""
    _, ms = assets()
    return {"home": ms["home"]["pose"], "cone": ms["home"]["cone"],
            "balance_cap": {b: v["cap"] for b, v in ms["home"]["balance"]["balls"].items()},
            "z": list(extent("z")), "tilt": {a: list(extent(a)) for a in ("roll", "pitch")}}
