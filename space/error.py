"""The operational error (web/motion/error.js): the machine's true pose differs
from the command (tracking, homing residual, backlash) by up to e of part
motion, |Δc| + rho·angle (mm; c the plate's rotation center). A pose belongs
to the motion space only if every pose of that ball is feasible with the
design clearance. The ball is read at 27 states besides the pose (the
twelve extremes: ±e along x, y, z, turned ±e/rho about x, y, z; the fifteen
two-axis mixes; each solved on the platform's branch), which give each
quantity's slopes and whole curvature (space/nbfall.py): its change over the
ball is bounded to second order, and past it by its source's ratio — how
fast the leg's joints' series shrink, order by order (a joint near a
singularity swings tens of degrees within 1.5 mm, where neither order
holds; at ratio ≥ 1 the pose stops, singular). Here the pose side — the
states, how far each joint turns over the ball, and whether every leg stays
within reach over the whole ball (slack: space/reach.py's residuals, each
by its own fall, as the states alone miss a leg leaving between them); the
meshes' side is space/drift.py.
"""

from __future__ import annotations

from functools import lru_cache
from types import MappingProxyType

import numpy as np

from . import ik, nbfall, reach
from .kin import euler_of, pose_T, rot, wrap

ERR = MappingProxyType({"e": 1.5, "rho": 150})  # tracking measured in the sim (0.9–1.5 mm at a 12° balance tilt)


def extremes(pose, center, err) -> np.ndarray:
    """The twelve extremes of the ball around `pose`: + then − (rotations about
    the world axes through the rotation center) -> 12×6."""
    out = np.empty((12, 6))
    ik.extremes(np.asarray(pose, float).copy(), np.asarray(center, float), float(err["e"]), float(err["rho"]), out)
    return out


def mixes(pose, center, err) -> np.ndarray:
    """The fifteen two-axis mixes of the ball around `pose` (space/nbfall.py:
    axes PA, PB at MIX each; turns about world axes through the rotation
    center, as the extremes') -> 15×6."""
    pose, e, rho = np.asarray(pose, float), float(err["e"]), float(err["rho"])
    w = nbfall.W[13:]
    out = np.tile(pose, (len(w), 1))
    out[:, :3] += e * w[:, :3]
    on, S = _turns(e, rho)
    out[on, 3:] = pose[3:] + np.degrees(wrap(np.radians(euler_of(S @ pose_T(pose, center)[0]) - pose[3:])))
    return out


@lru_cache(maxsize=8)
def _turns(e: float, rho: float) -> tuple:
    """The mixes' turns (the same for every pose): which mixes turn, and their rotations."""
    om = e / rho * nbfall.W[13:, 3:]
    th = np.linalg.norm(om, axis=1)
    on = th > 0
    S = rot(om[on] / th[on, None], th[on])
    on.flags.writeable = S.flags.writeable = False
    return on, S


def states(pose, center, err) -> np.ndarray:
    """The ball's states but the pose itself (space/nbfall.py): the twelve
    extremes, then the fifteen mixes -> 27×6."""
    return np.vstack([extremes(pose, center, err), mixes(pose, center, err)])


def _columns(x0, x):
    return np.ascontiguousarray(np.vstack([np.ravel(np.asarray(x0, float))[None],
                                           np.asarray(x, float).reshape(len(x), -1)]))


def curves(x0, x) -> np.ndarray:
    """Quantities x0 (…) and their values x at the states (27×…) -> …×3:
    each one's slope, curvature's share and ratio (space/nbfall.py)."""
    X = _columns(x0, x)
    out = np.empty((X.shape[1], 3))
    nbfall.curves(X, out)
    return out.reshape(np.shape(x0) + (3,))


def fall(x0, x, r) -> np.ndarray:
    """How far quantities x0 (…) can change over the ball from their values x
    at the states (27×…), their source shrinking by r (…, < 1) per order."""
    X = _columns(x0, x)
    out = np.empty(X.shape[1])
    nbfall.falls(X, np.ascontiguousarray(np.broadcast_to(r, np.shape(x0)), float).ravel(), out)
    return out.reshape(np.shape(x0))


def slack(P, err: dict) -> dict:
    """P at a solved pose -> {dq: 6×6 rad, ratio: 6 per leg, ball: the IK at the
    ball's states (space/platform.py Ball)}, or {stop} if within the error a leg can leave its
    IK or its branch (at a state, or between them: its reach residuals' fall)
    or come near a singularity (a joint's series over the ball not shrinking:
    ratio ≥ 1). A leg's ratio, the slowest any of its joints shrinks, sizes what lies
    past second order for everything the leg carries. P is left as it was."""
    q0, X = P.last_q(), states(P.last(), P.center, err)
    ball = P.solve_ball(X)
    if ball.fail is not None:
        _, legs_ok, jump = ball.fail
        legs = [i for i, ok in enumerate(legs_ok) if not ok]
        return {"stop": {"type": "branch" if jump.any() else "reach", "legs": legs, "within": err["e"]}}
    d = wrap(ball.q - q0)  # 27×6×6
    c = curves(np.zeros_like(q0), d)
    r = c[..., 2].max(1)
    res = reach.residuals(P, np.vstack([P.last()[None], X]))  # each pose on its own: one call
    r0, rx = res[0], res[1:]
    short = ~(r0 - fall(r0, rx, np.where(r < 1, r, 0.0)[:, None]) >= 0).all(-1)  # 6 legs (singular: 2nd order)
    if short.any():
        return {"stop": {"type": "reach", "legs": np.flatnonzero(short).tolist(), "within": err["e"]}}
    if (r >= 1).any():
        leg = int(np.argmax(r))
        return {"stop": {"type": "singular", "legs": np.flatnonzero(r >= 1).tolist(), "within": err["e"],
                         "joint": f"L{leg} {P.joints[leg][int(np.argmax(c[leg, :, 2]))]}"}}
    return {"ball": ball, "dq": fall(np.zeros_like(q0), d, r[:, None]), "ratio": r}
