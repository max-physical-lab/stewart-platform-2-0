"""The pivot action frame (an ablation, config `pivot_frame: true`): the full 6-D pose, its translation counted at the ball's pivot.

A tilt about the pose origin slides the plate under the ball by c·Δθ (c = the pivot's height above the origin): a
lateral jerk on the ball with every tilt change. In the pivot frame the action's rotation turns the plate about the
pivot c = [0, 0, top + (1 + k)·r] (the plate's top, the ball's radius and k: geometry, rl/env.py; no controller), and
its translation is the pivot's own: pose = (rot, t + (I − R(rot))·c). A coordinate change: invertible, all six
channels free, the same shield box (in the pose frame) after it, the shift taken at the box-clipped rotation (`delta`:
at the tilt limit the pivot does not slide). The delta family's only: its steps integrate, so every pose of the box is
reachable (tests/test_rl_pivot.py); the pose family's cube would not cover the box (a pose at an x edge with a tilt
needs |a_x| > 1). Units: offsets off the base, mm and deg, pose order.
"""

from __future__ import annotations

import numpy as np


def of_law(law: dict) -> np.ndarray:
    """(3,) mm: the machine's pivot c = [0, 0, top + (1 + k)·r] off the pose origin (the plate's top, the nominal ball)."""
    from balance.ball import BALLS
    b = BALLS[law["ball"]]
    return np.array([0.0, 0.0, float(law["plate"]["top"]) + (1 + b.k) * b.radius * 1e3])


def rotation(rpy: np.ndarray) -> np.ndarray:
    """(k, 3, 3) R = Rz(yaw)·Ry(pitch)·Rx(roll) of (k, 3) deg (balance/kin.py pose_rotation, batched)."""
    r, p, y = np.radians(rpy).T
    cr, sr, cp, sp, cy, sy = np.cos(r), np.sin(r), np.cos(p), np.sin(p), np.cos(y), np.sin(y)
    return np.stack([np.stack([cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr], -1),
                     np.stack([sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr], -1),
                     np.stack([-sp, cp * sr, cp * cr], -1)], 1)


def shift(rpy: np.ndarray, c: np.ndarray) -> np.ndarray:
    """(k, 3) mm: (I − R)·c, the origin's offset that keeps the plate point c where it was at rotation 0."""
    return c - rotation(rpy) @ c


def to_pose(piv: np.ndarray, c: np.ndarray) -> np.ndarray:
    """(k, 6) pose offsets from (k, 6) pivot-frame offsets."""
    piv = np.atleast_2d(piv)
    return np.concatenate([piv[:, :3] + shift(piv[:, 3:], c), piv[:, 3:]], 1)


def to_pivot(pose: np.ndarray, c: np.ndarray) -> np.ndarray:
    """(k, 6) pivot-frame offsets from (k, 6) pose offsets (to_pose's inverse)."""
    pose = np.atleast_2d(pose)
    return np.concatenate([pose[:, :3] - shift(pose[:, 3:], c), pose[:, 3:]], 1)


def delta(read: np.ndarray, a: np.ndarray, step: np.ndarray, c: np.ndarray, box: np.ndarray) -> np.ndarray:
    """The delta family in the pivot frame: (k, 6) pose offsets of the setpoint `a` steps (each axis `step`, mm/deg)
    off the read pose (k, 6), the step taken in pivot coordinates. The shift (I − R)·c is the box-clipped rotation's
    (`box` (6,): the shield's, mm/deg): at the tilt limit the pivot does not slide; the rotation is returned unclipped and
    the shield's clip (rl/env.py, rl/policy.py) then cuts rotation and translation, charging what it cut."""
    piv = to_pivot(read, c) + a * step
    rot = np.clip(piv[:, 3:], -box[3:], box[3:])
    return np.concatenate([piv[:, :3] + shift(rot, c), piv[:, 3:]], 1)
