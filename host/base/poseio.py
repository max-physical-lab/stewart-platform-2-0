"""A pose from outside (a page's message): 6 finite numbers [x, y, z mm, roll, pitch, yaw deg], and the JSON numbers a message carries.
A module of its own with numpy and the refusal only: the real machine's path imports it (host/served/realmove.py)."""

from __future__ import annotations

import math

import numpy as np

from host.base.refused import Refused


def number(x, name: str) -> float:
    if isinstance(x, bool) or not isinstance(x, (int, float)) or not math.isfinite(x):
        raise Refused(f"{name} {x!r} is not a finite number")
    return float(x)


def body_pose(body: dict) -> list:
    pose = body.get("pose")
    if not isinstance(pose, list) or len(pose) != 6:
        raise Refused(f"pose {pose!r}: want [x, y, z, roll, pitch, yaw] (mm, deg)")
    return [number(x, "pose") for x in pose]


def as_pose(x) -> np.ndarray:
    """A pose from outside (a page): 6 finite numbers [mm, deg], else ValueError."""
    p = np.asarray(x, float)
    if p.shape != (6,) or not np.isfinite(p).all():
        raise ValueError(f"pose {x!r}: want 6 finite numbers [x, y, z mm, roll, pitch, yaw deg]")
    return p
