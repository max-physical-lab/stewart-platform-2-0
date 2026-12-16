"""The operational error: the machine's true pose differs
from the command (tracking, homing residual, backlash) by up to e of part
motion, |Δc| + rho·angle (mm; c the plate's rotation center). A pose belongs
to the motion space only if every pose of that ball is feasible with the
design clearance. The ball is read at 27 states besides the pose (the
twelve extremes: ±e along x, y, z, turned ±e/rho about x, y, z; the fifteen
two-axis mixes; each solved on the platform's branch), which give each
quantity's slopes and whole curvature (space/nbfall.py): its change over the
ball is bounded to second order, and past it by its own sources' ratio
(ratios: how fast the joints it is read through shrink, order by order — a
joint near a singularity swings tens of degrees within 1.5 mm, where
neither order holds; at a ratio ≥ 1 the pose stops, singular). Here the
pose side — the states, how far each joint turns over the ball, and
whether every leg stays within reach over the whole ball (slack:
space/reach.py's residuals, each by its own fall, as the states alone miss
a leg leaving between them); the meshes' side is space/drift.py.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from types import MappingProxyType

import numpy as np

from . import ikpose, nbfall, reach
from kin.crank import euler_of
from .legkin import pose_T
from core.angle import wrap
from core.rot import rot

Err = Mapping[str, float]  # the operational error: {e: mm, rho: mm/rad}
# e: tracking measured in the sim (0.9-1.5 mm at a 12 deg balance tilt). rho 150 mm/rad has no source (chosen).
# Both are to be replaced by the real-machine residual fit, which is not yet run.
ERR: Err = MappingProxyType({"e": 1.5, "rho": 150})


def extremes(pose, center, err) -> np.ndarray:
    """The twelve extremes of the ball around `pose`: + then − (rotations about
    the world axes through the rotation center) -> 12×6."""
    out = np.empty((12, 6))
    ikpose.extremes(np.asarray(pose, float).copy(), np.asarray(center, float), float(err["e"]), float(err["rho"]), out)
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
    return np.ascontiguousarray(
        np.vstack([np.ravel(np.asarray(x0, float))[None], np.asarray(x, float).reshape(len(x), -1)])
    )


def curves(x0, x) -> np.ndarray:
    """Quantities x0 (…) and their values x at the states (27×…) -> …×3:
    each one's slope, curvature's share and ratio (space/nbfall.py)."""
    X = _columns(x0, x)
    out = np.empty((X.shape[1], 3))
    nbfall.curves(X, out)
    return out.reshape(np.shape(x0) + (3,))


def fall(x0, x, r, form: tuple = nbfall.FORM) -> np.ndarray:
    """How far quantities x0 (…) can change over the ball from their values x
    at the states (27×…), their sources shrinking by r (…, < 1) per order."""
    X = _columns(x0, x)
    out = np.empty(X.shape[1])
    nbfall.falls(X, np.ascontiguousarray(np.broadcast_to(r, np.shape(x0)), float).ravel(), tuple(map(float, form)), out)
    return out.reshape(np.shape(x0))


def ratios(c, d, err) -> dict:
    """The joints' curves c (6×6×3: space/nbfall.py's slope, curvature's
    share, ratio) and swings d over the states (27×6×6) -> each quantity's
    ratio from its own sources (legs × the chain A Rc R1 Rr R2 R3):
      joint: its own and those upstream of it (it is solved from them);
      body (crank … fork): the joints between the frame and it, and at least
        their turn (a turn by α: its terms past the second shrink by
        α/(n + 1) ≤ α/3 per order, a pair's relative turn is at most twice
        the larger: the turn itself; each joint's to second order, slope +
        curvature's share, as a ratio is itself an estimate); the mount is
        bolted to the plate, rigid with the pose: the ball's own turn e/ρ;
      reach: each residual's (space/reach.py): the joints it is computed
        from — the crank's reach none (the pose), the lower pair's A, the
        gimbal's A, Rc, R1 — not those solved from it (their root, where
        it reaches 0, is no term of its own series); at least the turn it
        is read through, theirs and the plate's;
    and dq (6×6 rad, each joint's swing at its ratio). A ratio ≥ 1 is a
    singularity within the ball (inf past it)."""
    joint = np.maximum.accumulate(c[..., 2], axis=1)
    rigid = float(err["e"]) / float(err["rho"])
    turn = np.cumsum(c[..., 0] + c[..., 1], axis=1)
    body = np.maximum(joint, turn)
    body[:, 5] = rigid
    up = np.column_stack([np.zeros(len(joint)), joint[:, 0], joint[:, 2]])  # computed from: the pose; A; A Rc R1
    reach_ = np.maximum(up, np.column_stack([np.zeros(len(turn)), turn[:, 0], turn[:, 2]]) + rigid)
    return {"joint": joint, "body": body, "reach": reach_, "rigid": rigid, "dq": fall(np.zeros(joint.shape), d, joint)}


def slack(P, err: Err) -> dict:
    """P at a solved pose -> {dq: 6×6 rad, ratio: 6×6 each body's (crank …
    mount; ratios), rigid: the plate's, ball: the IK at the ball's states
    (space/tracked_platform.py Ball)}, or {stop} if within the error a leg can leave
    its IK or its branch (at a state, or between them: its reach residuals'
    fall) or come near a singularity (a joint's series over the ball not
    shrinking: ratio ≥ 1). P is left as it was."""
    q0, X = P.last_q(), states(P.last(), P.center, err)
    ball = P.solve_ball(X)
    if ball.fail is not None:
        _, legs_ok, jump = ball.fail
        legs = [i for i, ok in enumerate(legs_ok) if not ok]
        return {"stop": {"type": "branch" if jump.any() else "reach", "legs": legs, "within": err["e"]}}
    d = wrap(ball.q - q0)  # 27×6×6
    c = curves(np.zeros_like(q0), d)
    k = ratios(c, d, err)
    r0, rx = reach.residuals(P, P.last()[None])[0], ball.res  # the ball's: its solve's (reach's, the same form)
    rr = np.where(k["reach"] < 1, k["reach"], 0.0)  # singular: 2nd order, then the singular stop
    short = ~(r0 - fall(r0, rx, rr, nbfall.FORM_REACH) >= 0).all(-1)  # 6 legs
    if short.any():
        return {"stop": {"type": "reach", "legs": np.flatnonzero(short).tolist(), "within": err["e"]}}
    r = c[..., 2].max(1)
    sing = (r >= 1) | (k["reach"] >= 1).any(1) | (k["body"] >= 1).any(1)  # a ratio ≥ 1: its own, or a turn of ≥ 1 rad
    if sing.any():
        leg = int(np.argmax(np.where(sing, r, -1.0)))
        j = int(np.argmax(c[leg, :, 2])) if r[leg] >= 1 else int(np.argmax(k["dq"][leg]))
        return {
            "stop": {
                "type": "singular",
                "legs": np.flatnonzero(sing).tolist(),
                "within": err["e"],
                "joint": f"L{leg} {P.joints[leg][j]}",
            }
        }
    return {"ball": ball, "dq": k["dq"], "ratio": k["body"], "rigid": k["rigid"]}
