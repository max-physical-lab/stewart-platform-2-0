"""The plate tilted about a pivot: a plate normal's (roll, pitch), and the pose that turns the plate by them about a point
c on its axis (mm, in the pose's frame) without moving c. The balancer's command (control/balancer.py) and the certified tilt
cone (control/envelope.py, control/cone.py, space/oracle.py) are both this map."""

from __future__ import annotations

import math

import numpy as np

from core.angle import DEG
from kin.crank import pose_rotation


def normal_tilt(n) -> tuple[float, float]:
    """(roll, pitch) deg of a plate whose unit normal's horizontal part is n = (sin pitch, −sin roll·cos pitch)."""
    pitch = np.arcsin(n[0])
    return float(np.arcsin(-n[1] / np.cos(pitch)) / DEG), float(pitch / DEG)


def toward(theta: float, push: float) -> tuple[float, float]:
    """(roll, pitch) deg whose plate normal leans θ deg toward azimuth `push` deg: normal_tilt's map in math.degrees rounding (not
    / DEG), the rounding motion_space JSON's certified home.balance caps were computed with (1 ulp apart on 22 % of the grid)."""
    n = math.sin(math.radians(theta)) * np.array([math.cos(math.radians(push)), math.sin(math.radians(push))])
    pitch = math.asin(n[0])
    return math.degrees(math.asin(-n[1] / math.cos(pitch))), math.degrees(pitch)


def lean(pose) -> float:
    """θ deg: the plate normal's tilt from vertical at a yaw-free pose (`toward`'s inverse: the one owner of the tilt a pose has)."""
    return math.degrees(math.acos(min(1.0, math.cos(math.radians(pose[3])) * math.cos(math.radians(pose[4])))))


def about(c, roll: float, pitch: float) -> np.ndarray:
    """The pose offset (mm, deg) that tilts the plate by (roll, pitch) about c, c staying where it is."""
    c = np.asarray(c, float)
    return np.array([*(c - pose_rotation(roll, pitch, 0) @ c), roll, pitch, 0])


def tilt_pose(home, c, theta: float, push: float) -> np.ndarray:
    """The pose that leans the plate θ deg toward `push` about pivot c from `home`."""
    return np.asarray(home, float) + about(c, *toward(theta, push))
