"""Pose <-> crank angles in Python for the host loop: web/kin's crank solve.

Pose = [x, y, z mm, roll, pitch, yaw deg] relative to home, rotating about
the platform center: R = Rz(yaw)·Ry(pitch)·Rx(roll) (web/kin/math.js poseT).
Only the crank angle is needed to drive a leg; it is web/kin/leg.js
crankAngles (the RUS distance equation, two branches, the one nearest the
previous angle kept). Angles are web/kin's q[0], i.e. the MJCF A joint's
qpos. tests/test_balance_parts.py pins it to web/kin.
"""

from __future__ import annotations

import numpy as np

DEG = np.pi / 180


def _rot(w, a: float) -> np.ndarray:
    k = np.array([[0, -w[2], w[1]], [w[2], 0, -w[0]], [-w[1], w[0], 0]])
    return np.eye(3) + np.sin(a) * k + (1 - np.cos(a)) * k @ k


def pose_rotation(roll: float, pitch: float, yaw: float) -> np.ndarray:
    """deg -> R = Rz(yaw)·Ry(pitch)·Rx(roll)."""
    return _rot([0, 0, 1], yaw * DEG) @ _rot([0, 1, 0], pitch * DEG) @ _rot([1, 0, 0], roll * DEG)


def pose_of(R: np.ndarray, offset_mm) -> np.ndarray:
    """Inverse of pose_rotation plus the center's offset: the pose [mm, deg]."""
    pitch = np.arcsin(np.clip(-R[2, 0], -1, 1))
    roll, yaw = np.arctan2(R[2, 1], R[2, 2]), np.arctan2(R[1, 0], R[0, 0])
    return np.array([*offset_mm, roll / DEG, pitch / DEG, yaw / DEG])


def _wrap(x):
    return np.arctan2(np.sin(x), np.cos(x))


class CrankIK:
    """Crank angles (rad) of every leg for a pose, on the branch of `prev`."""

    def __init__(self, rig: dict):
        self.center = np.asarray(rig["platform"]["center"], float)
        legs = []
        for g in rig["legs"]:
            a = g["joints"][0]
            p, w = np.asarray(a["point"], float), np.asarray(a["dir"], float)
            w /= np.linalg.norm(w)
            lower, upper = np.asarray(g["lower"], float), np.asarray(g["upper"], float)
            pivot = p + w * ((lower - p) @ w)
            r0 = lower - pivot
            c = np.linalg.norm(r0)
            e1 = r0 / c
            legs.append({"w": w, "pivot": pivot, "c": c, "e1": e1, "e2": np.cross(w, e1),
                         "rod": np.linalg.norm(upper - lower),  # derived, as web/kin
                         "upper": np.asarray(g["mount"]["R"]) @ upper + g["mount"]["t"]})
        self.legs = legs

    def solve(self, pose, prev) -> np.ndarray:
        """pose -> crank angles; raises ValueError where a leg cannot close."""
        R = pose_rotation(*pose[3:])
        t = self.center - R @ self.center + np.asarray(pose[:3], float)
        out = np.empty(len(self.legs))
        for i, g in enumerate(self.legs):
            u = R @ g["upper"] + t - g["pivot"]  # mount i at Tp·M_i: its upper center
            a, b = u @ g["e1"], u @ g["e2"]
            h, k = np.hypot(a, b), (u @ u + g["c"] ** 2 - g["rod"] ** 2) / (2 * g["c"])
            if abs(k) > h:
                raise ValueError(f"pose {list(pose)} out of reach (leg {i})")
            base, d = np.arctan2(b, a), np.arccos(k / h)
            cands = _wrap(np.array([base - d, base + d]))
            out[i] = cands[np.argmin(np.abs(_wrap(cands - prev[i])))]
        return out
