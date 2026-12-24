"""The plate tilted about a pivot: the (roll, pitch) that lean it a given way, and the pose that turns the plate by them about a
point c on its axis (mm, in the pose's frame) without moving c. The certified tilt cone (control/envelope.py, control/cone.py,
space/oracle.py) is this map. The balancer's command (control/balancer.py) is a separate compiled map from the ball's acceleration
(control/ctlkernel.py tilt_pose, a different signature); it is not this function and is not checked equal to it (#858)."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from kin.crank import pose_rotation


def toward(theta: float, push: float) -> tuple[float, float]:
    """(roll, pitch) deg whose plate normal leans θ deg toward azimuth `push` deg, in math.degrees rounding (not / DEG): the rounding motion_space JSON's certified home.balance caps were computed with (1 ulp apart on 22 % of the grid)."""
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


@dataclass(frozen=True, eq=False)
class TiltCone:
    """The certified tilt cone as one region (control/cone.py): `home` (mm, deg: a level pose) tilted up to `cap_deg` toward any azimuth about `pivot`
    (mm). A pose is in it only if its translation is the one its whole tilt has about the pivot: `place`."""

    home: np.ndarray
    pivot: np.ndarray
    cap_deg: float

    def __post_init__(self) -> None:
        if np.any(np.asarray(self.home, float)[3:]):
            raise ValueError(f"TiltCone: home {list(self.home)} is not level: the cone is certified about a level pose")

    def place(self, pose) -> np.ndarray:
        """The cone's pose at `pose`'s own roll and pitch."""
        return np.asarray(self.home, float) + about(self.pivot, float(pose[3]), float(pose[4]))

    def room(self, level) -> float:
        """deg: the largest tilt that stays inside the cap when it is added to the offset `level` (its roll and pitch), whichever way it points. (The
        lean, acos(cos roll cos pitch), grows by at most the length of a step in (roll, pitch).)"""
        return self.cap_deg - math.hypot(float(level[3]), float(level[4]))
