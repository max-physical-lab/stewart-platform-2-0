"""The machine's catching limits from the model (rig.json, servo.json, motion_space.json).

- Heave speed cap V(z): every crank at SPEED_SHARE of the host's motor-speed cap
  (balance/servo.py RPM_MAX, 2500 RPM, the F5 speed field: K8's limit-cycle onset
  scaled to the 24 V supply, less 5 %; balance/servo.py rpm_cap) through the 16:1 gearbox, divided by the steepest leg's |dq/dz| (IK
  Jacobian, balance/kin.py), over the centre line's z range (motion_space.json
  home.heave, catching/heave.py: the R1 floor and the ceiling with the error;
  z_range: the planners' bounds, less the tracking error).
- Normal speed: the same cap for a translation along a tilted plate's normal.
- Tilt cone at home and the stroke from motion_space.json.
Units: mm, deg, s.
"""

from __future__ import annotations

import json
import math
import warnings
from functools import lru_cache
from pathlib import Path

import numpy as np

from balance.kin import CrankIK
from host.machine import RPM_MAX
from space.scene import stamp

ASSETS = Path(__file__).resolve().parent.parent / "web" / "assets"
SPEED_SHARE = 0.8  # of the F5 speed field (the host's cap) a plan may use; the rest is the drives' catch-up
# (planned at the field itself, the live drives sat at 100 % load through a dock, 4.65 mm behind, the plate
# skewed 2 mm, 0.7°): host/plan.py keeps the same share of the torque ceiling
RPM = SPEED_SHARE * RPM_MAX  # motor RPM the planners stay under
Z_STEP = 2.5  # mm: heave table spacing
AXES = ("x", "y", "z", "roll", "pitch", "yaw")  # motion_space.json extents, by index


_BUILT: list = [None]  # the build products' stamp (space/scene.py) the caches below were read at


@lru_cache(maxsize=1)
def assets() -> tuple[dict, dict]:
    _BUILT[0] = stamp(ASSETS)
    return (json.loads((ASSETS / "rig.json").read_text()), json.loads((ASSETS / "motion_space.json").read_text()))


def home_z() -> float:
    """mm: home's pose z (motion_space.json home.pose): where the balancer holds the plate and the
    caps below are read by default."""
    return float(assets()[1]["home"]["pose"][2])


def fresh() -> None:
    """Read the assets anew if a rebuild changed them since (~30 µs: once per Catch, not per plan; the
    caches here would otherwise keep the old rig and motion space for the process's life)."""
    if _BUILT[0] is not None and stamp(ASSETS) != _BUILT[0]:
        refresh()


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


Z_WAIT = 25.0  # mm: the pose z a catch prefers to wait level at (wait_z: inside the plans' range): low, where the
# slide's lateral reach and V(z) are larger (catching/lateral.py; the frontier's steer at 25, docs/catching-frontier.md)
TRACK_MM = 0.4  # mm: a plan's tracking error on the live machine (catching/stroke.py: 500 mm/s tracked to 0.31 mm)


def heave() -> dict:
    """motion_space.json home.heave: the centre line's z range with the operating error (catching/heave.py)."""
    h = assets()[1]["home"].get("heave")
    if h is None:
        raise RuntimeError("motion_space.json has no home.heave (Catch's z range): run `uv run python -m catching.heave` "
                           "(npm run space's step)")
    return h


def z_range() -> tuple[float, float]:
    """(z min, z max) mm a plan may reach: the centre line's certified range less the tracking error."""
    h = heave()
    return h["min"] + TRACK_MM, h["max"] - TRACK_MM


def wait_z() -> float:
    """The pose z a catch waits at (host Catch, the oracle, the studies): Z_WAIT, or the nearest end of
    z_range() when a rebuild moved it past (today [-18.23, 86.73]: 85, 1.73 mm under the ceiling), said
    once per range. The assets as they are now (fresh: a long-lived process after a rebuild); every entry
    point reads it once at its start (Catch(), oracle.catch, the studies), so its tables are the new ones."""
    fresh()
    lo, hi = z_range()
    z = min(max(Z_WAIT, lo), hi)
    if z != Z_WAIT and (lo, hi) not in _CLAMPED:
        _CLAMPED.add((lo, hi))
        warnings.warn(f"wait_z: Z_WAIT {Z_WAIT} is outside the plans' range [{lo:.2f}, {hi:.2f}] mm "
                      f"(motion_space.json home.heave): a catch waits at {z:.2f}", stacklevel=2)
    return z


_CLAMPED: set = set()  # the ranges wait_z has said it clamped in


@lru_cache(maxsize=4)
def heave_table(rpm: float = RPM) -> tuple[np.ndarray, np.ndarray]:
    """(z grid, V(z) mm/s) at the center, level, over the centre line's z range (home.heave; 0 where the IK
    does not close, and past the grid)."""
    h = heave()  # its grid covers the range and a step past each end (the bound itself is z_range's)
    zg = np.arange(np.floor(h["min"] / Z_STEP) * Z_STEP, h["max"] + Z_STEP, Z_STEP)

    def cap(z):
        try:
            return speed_cap([0, 0, z, 0, 0, 0], [0, 0, 1, 0, 0, 0], rpm)
        except ValueError:
            return 0.0

    return zg, np.array([cap(z) for z in zg])


def refresh() -> None:
    """Read the assets anew (fresh, when a rebuild changed them): the caches above are per build."""
    assets.cache_clear()
    ik.cache_clear()
    heave_table.cache_clear()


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
