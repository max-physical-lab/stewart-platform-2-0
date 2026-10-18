"""The operational error (web/motion/error.js): the machine's true pose differs
from the command (tracking, homing residual, backlash) by up to e of part
motion, |Δc| + rho·angle (mm; c the plate's rotation center). A pose belongs
to the motion space only if every pose of that ball is feasible with the
design clearance, to first order. The ball is the hull of a translation ≤ e
and a rotation ≤ e/rho, so a quantity linear in the pose error changes over
it by at most the larger of its Euclidean sums over the translation and the
rotation axes, read at the twelve extremes (the pose moved ±e along x, y, z,
turned ±e/rho about x, y, z; each solved on the platform's branch). Here the
pose side — the extremes, how far each joint turns over them, and whether
every leg stays within reach over the whole ball (slack: space/reach.py's
residuals, each bounded by its own first-order fall, as the extremes alone
miss a leg leaving between them); the meshes' side is space/drift.py.
"""

from __future__ import annotations

from types import MappingProxyType

import numpy as np

from . import ik, reach
from .kin import wrap

ERR = MappingProxyType({"e": 1.5, "rho": 150})  # tracking measured in the sim (0.9–1.5 mm at a 12° balance tilt)


def hull(d) -> float:
    """The larger of the two halves' Euclidean sums of six per-axis magnitudes."""
    d = np.asarray(d, float)
    return float(max(np.linalg.norm(d[..., :3]), np.linalg.norm(d[..., 3:6])))


def extremes(pose, center, err) -> np.ndarray:
    """The twelve extremes of the ball around `pose`: + then − (rotations about
    the world axes through the rotation center) -> 12×6."""
    out = np.empty((12, 6))
    ik.extremes(np.asarray(pose, float).copy(), np.asarray(center, float), float(err["e"]), float(err["rho"]), out)
    return out


def fall(x0, x) -> np.ndarray:
    """First-order fall over the ball of quantities x0 (…) from their values
    at the twelve extremes x (12×…): per axis the larger change, then hull."""
    f = np.abs(np.asarray(x, float) - x0)
    f = np.maximum(f[:6], f[6:12])
    return np.maximum(np.sqrt((f[:3] ** 2).sum(0)), np.sqrt((f[3:6] ** 2).sum(0)))


def slack(P, err: dict) -> dict:
    """P at a solved pose -> {dq: 6×6 rad, ext: the twelve extremes' IK
    reports}, or {stop} if a leg can leave its IK (or its branch) within the
    error: at an extreme, or between them (its reach residual's fall). P is
    left as it was."""
    q0, X = P.last_q(), extremes(P.last(), P.center, err)
    ext = P.solve_many(X)
    for r in ext:
        if not r.ok:
            legs = [i for i, ok in enumerate(r.legs_ok) if not ok]
            return {"stop": {"type": "branch" if r.jump.any() else "reach", "legs": legs, "within": err["e"]}}
    r0, rx = reach.residuals(P, P.last()[None])[0], reach.residuals(P, X)
    short = ~(r0 - fall(r0, rx) >= 0).all(-1)  # 6 legs
    if short.any():
        return {"stop": {"type": "reach", "legs": np.flatnonzero(short).tolist(), "within": err["e"]}}
    d = np.abs(wrap(np.stack([r.q for r in ext]) - q0))  # 12×6×6
    return {"ext": ext, "dq": fall(0, d)}
