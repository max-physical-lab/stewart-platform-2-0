"""The region's coordinates (rl/region.py re-exports them): its pivot c (box.json "frame") and the maps between the
pose and u = [x′, y′, z, roll, pitch, yaw] about it."""

from __future__ import annotations

import functools
import json
from pathlib import Path

import numpy as np

__all__ = ["frame", "from_pose", "shift", "to_pose"]


def frame() -> np.ndarray:
    """(3,) mm: the region's pivot c. Its coordinates u = [x′, y′, z, roll, pitch, yaw] (offsets about home) map to the
    pose as pose = home + to_pose(u) = home + u + [(I − R(roll, pitch, yaw))·c, 0, 0, 0]: a pure-tilt u turns the plate
    about c (box.json "frame": "pivot" with "pivot": c, space/box.py's pivot-frame box), so the half-widths bound the
    translation the ball's contact feels (the oracle's p, rl/oracle.py: its authority reads box() as is). The pose
    frame (box A, the interim box): c = 0, to_pose the identity, every caller bit for bit as before."""
    from .region import certified_path, kind  # rl/region.py re-exports this module: no cycle at import

    return _frame(kind(), str(certified_path()))


@functools.cache
def _frame(k: str, path: str) -> np.ndarray:
    out = np.zeros(3)
    if k == "certified":
        d = json.loads(Path(path).read_text())
        f = d.get("frame", "pose")
        if f == "pivot":
            c = np.asarray(d.get("pivot", ()), float)
            if c.shape != (3,) or not np.isfinite(c).all():
                raise RuntimeError(f"{Path(path).name}: a pivot-frame box needs \"pivot\": [x, y, z] mm, has {d.get('pivot')!r}")
            out = c
        elif f != "pose":
            raise RuntimeError(f"{Path(path).name}: frame {f!r} (pose | pivot)")
    out.flags.writeable = False
    return out


def shift(rpy: np.ndarray, c: np.ndarray) -> np.ndarray:
    """(..., 3) mm: (I − R)·c for (..., 3) deg, R = Rz(yaw)·Ry(pitch)·Rx(roll) (balance/kin.py pose_rotation)."""
    r, p, y = np.moveaxis(np.radians(rpy), -1, 0)
    cr, sr, cp, sp, cy, sy = np.cos(r), np.sin(r), np.cos(p), np.sin(p), np.cos(y), np.sin(y)
    rows = ((cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr), (sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr),
            (-sp, cp * sr, cp * cr))
    return np.stack([c[i] - (R0 * c[0] + R1 * c[1] + R2 * c[2]) for i, (R0, R1, R2) in enumerate(rows)], -1)


def to_pose(u: np.ndarray) -> np.ndarray:
    """(..., 6) pose offsets of the region's coordinates u (mm, deg off home)."""
    u, c = np.asarray(u, float), frame()
    if not c.any():
        return u
    out = u.copy()
    out[..., :3] += shift(u[..., 3:], c)
    return out


def from_pose(x: np.ndarray) -> np.ndarray:
    """(..., 6) the region's coordinates of pose offsets x (to_pose's inverse: the rotation is the same in both)."""
    x, c = np.asarray(x, float), frame()
    if not c.any():
        return x
    out = x.copy()
    out[..., :3] -= shift(x[..., 3:], c)
    return out
