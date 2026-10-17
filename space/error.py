"""The operational error (web/motion/error.js): the machine's true pose differs
from the command (tracking, homing residual, backlash) by up to e of part
motion, |Δc| + rho·angle (mm; c the plate's rotation center). A pose belongs
to the motion space only if every pose of that ball is feasible with the
design clearance, to first order. The ball is the hull of a translation ≤ e
and a rotation ≤ e/rho, so a quantity linear in the pose error changes over
it by at most the larger of its Euclidean sums over the translation and the
rotation axes, read at the twelve extremes (the pose moved ±e along x, y, z,
turned ±e/rho about x, y, z; each solved on the platform's branch). Here the
pose side — the extremes, and how far each joint turns over them (slack);
the meshes' side is space/drift.py.
"""

from __future__ import annotations

import numpy as np

from .kin import DEG, euler_of, pose_T, rot, wrap

ERR = {"e": 1.5, "rho": 150}  # tracking measured in the sim (0.9–1.5 mm at a 12° balance tilt)
_AX = np.eye(3)


def hull(d) -> float:
    """The larger of the two halves' Euclidean sums of six per-axis magnitudes."""
    d = np.asarray(d, float)
    return float(max(np.linalg.norm(d[..., :3]), np.linalg.norm(d[..., 3:6])))


def both(f) -> np.ndarray:
    """Per axis the larger of the + and − extremes' magnitudes (f: 12 values, + then −)."""
    f = np.abs(np.asarray(f, float))
    return np.maximum(f[:6], f[6:12])


def extremes(pose, center, err: dict) -> np.ndarray:
    """The twelve extremes of the ball around `pose`: + then − (rotations about
    the world axes through the rotation center) -> 12×6."""
    pose = np.asarray(pose, float)
    R = pose_T(pose, center)[0]
    e, rho, out = err["e"], err["rho"], []
    for s in (1, -1):
        for k in range(3):
            p = pose.copy()
            p[k] += s * e
            out.append(p)
        for k in range(3):
            a = euler_of(rot(_AX[k], s * e / rho) @ R)
            out.append(np.concatenate([pose[:3], pose[3:] + wrap((a - pose[3:]) * DEG) / DEG]))
    return np.array(out)


def slack(P, err: dict) -> dict:
    """P at a solved pose -> {dq: 6×6 rad, ext: the twelve extremes' IK
    reports}, or {stop} if one does not solve on P's branch (reach / branch,
    within the error). P is left as it was."""
    q0, ext = P.last_q(), P.solve_many(extremes(P.last(), P.center, err))
    for r in ext:
        if not r.ok:
            legs = [i for i, ok in enumerate(r.legs_ok) if not ok]
            return {"stop": {"type": "branch" if r.jump.any() else "reach", "legs": legs, "within": err["e"]}}
    d = np.abs(wrap(np.stack([r.q for r in ext]) - q0))  # 12×6×6
    dq = np.maximum(np.linalg.norm(np.maximum(d[:3], d[6:9]), axis=0), np.linalg.norm(np.maximum(d[3:6], d[9:12]), axis=0))
    return {"ext": ext, "dq": dq}
