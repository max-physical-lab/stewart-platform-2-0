"""The pose side of the FAST check (space/stops.py kinematic: the error ball's states, their IK, the joints' swings and ratios, the reach
residuals, the conditioning margin) for a block of poses at once: space/error.py's slack and space/condition.py's first, the same
operations on the same values with a leading axis for the pose, so the same bits per pose (tests/test_walkbatch.py holds each quantity
to the one-pose path's). A pose it cannot answer as `check` does is flagged, not judged: a stop, a leg the walked solve would subdivide for,
a joint range — the batched walk (space/walkbatch.py) hands the flagged poses to `Space.check`, which decides them."""

from __future__ import annotations

import numpy as np

from core.angle import wrap
from . import nbfall, ikpose
from .condition import COND, E_FALL, FALL, sigma
from .error import _turns
from .legkin import MAX_JOINT_STEP, pose_T
from .tracked_platform import Platform
from .walkkern import euler_many, extremes_many, reach_many

SIGMA_GUARD = 1e-9  # a σ within this of the margin is the one-pose path's to judge (σ's rounding between two LAPACK calls is ~1e-15)


def states(pose, center, err) -> np.ndarray:
    """space/error.py states for each pose (n×6) -> n×27×6: the twelve extremes, then the fifteen mixes."""
    n, e, rho = len(pose), float(err["e"]), float(err["rho"])
    out = np.empty((n, 27, 6))
    extremes_many(np.ascontiguousarray(pose), np.asarray(center, float), e, rho, out[:, :12])
    w = nbfall.W[13:]
    mix = np.repeat(pose[:, None, :], len(w), 1)
    mix[:, :, :3] += e * w[:, :3]
    on, S = _turns(e, rho)
    turned = np.matmul(S[None], pose_T(pose, center)[0][:, None])  # n×K×3×3
    ang = np.empty((n * len(S), 3))
    euler_many(np.ascontiguousarray(turned.reshape(-1, 3, 3)), ang)
    mix[:, on, 3:] = pose[:, None, 3:] + np.degrees(wrap(np.radians(ang.reshape(n, len(S), 3) - pose[:, None, 3:])))
    out[:, 12:] = mix
    return out


def _columns(x0, x) -> np.ndarray:
    """Quantities x0 (n×k) and their values x at the states (n×27×k) -> (28, n·k): column p·k + j the one-pose _columns' j of pose p."""
    n, k = x0.shape
    X = np.empty((x.shape[1] + 1, n, k))
    X[0], X[1:] = x0, x.transpose(1, 0, 2)
    return X.reshape(len(X), n * k)


def curves(x) -> np.ndarray:
    """space/error.py curves of zero at the pose and x (n×27×…) at the states -> n×…×3."""
    n, tail = len(x), x.shape[2:]
    X = _columns(np.zeros((n, int(np.prod(tail)))), x.reshape(n, 27, -1))
    out = np.empty((X.shape[1], 3))
    nbfall.curves(X, out)
    return out.reshape((n, *tail, 3))


def fall(x0, x, r, form: tuple = nbfall.FORM) -> np.ndarray:
    """space/error.py fall for each pose: x0 (n×…), x (n×27×…), r (n×…)."""
    n, tail = len(x0), x0.shape[1:]
    X = _columns(x0.reshape(n, -1), x.reshape(n, 27, -1))
    out = np.empty(X.shape[1])
    nbfall.falls(X, np.ascontiguousarray(r, float).ravel(), tuple(map(float, form)), out)
    return out.reshape((n, *tail))


def ratios(c, d, err) -> dict:
    """space/error.py ratios for each pose (c n×6×6×3, d n×27×6×6)."""
    joint = np.maximum.accumulate(c[..., 2], axis=2)
    rigid = float(err["e"]) / float(err["rho"])
    turn = np.cumsum(c[..., 0] + c[..., 1], axis=2)
    body = np.maximum(joint, turn)
    body[..., 5] = rigid
    zero = np.zeros(joint.shape[:2])
    up = np.stack([zero, joint[..., 0], joint[..., 2]], axis=-1)
    reach_ = np.maximum(up, np.stack([zero, turn[..., 0], turn[..., 2]], axis=-1) + rigid)
    return {"joint": joint, "body": body, "reach": reach_, "rigid": rigid, "dq": fall(np.zeros(joint.shape), d, joint)}


def kinematic(P: Platform, pose, q, Rp, tp, err) -> dict:
    """The pose side for each pose of a block (pose n×6 solved, q n×6×6 its joints, Rp n×3×3 and tp n×3 its plate) -> {flag: n bool, the
    poses the one-pose path does not pass (or would walk a state for): dq, ratio n×6×6, rigid; qb n×27×6×6 and Tb (R, t) the ball's solved
    states}. Its judgements are slack's (a leg out of reach or past its branch, a ratio ≥ 1, a reach residual's fall), then condition.first's."""
    X = states(pose, P.center, err)
    Tb, r = P._attempt(X, q[:, None], P.branches)
    bad = (r["flip"] | (np.abs(wrap(r["q"] - q[:, None])).max(-1) > MAX_JOINT_STEP)).any((-1, -2)) | ~r["ok"].all(
        (-1, -2)
    )
    d = wrap(r["q"] - q[:, None])
    c = curves(d)
    k = ratios(c, d, err)
    n = len(pose)
    Rt0, tt0 = np.empty((n, 6, 3, 3)), np.empty((n, 6, 3))
    ikpose.targets(np.ascontiguousarray(pose), P.center, *P.mounts, np.empty((n, 3, 3)), np.empty((n, 3)), Rt0, tt0)
    r0 = np.empty((n, 6, 3))
    reach_many(
        (
            P.legs.P,
            P.legs.W,
            P.legs.lower,
            P.legs.upper,
            P.legs.d0,
            P.legs.rod,
            P.legs.pivot,
            P.legs.c,
            P.legs.e1,
            P.legs.e2,
        ),
        Rt0,
        tt0,
        np.ascontiguousarray(q),
        np.asarray(P.branches, np.int64),
        r0,
    )
    rr = np.where(k["reach"] < 1, k["reach"], 0.0)
    short = ~(r0 - fall(r0, r["res"], rr, nbfall.FORM_REACH) >= 0).all(-1)
    sing = (c[..., 2].max(2) >= 1) | (k["reach"] >= 1).any(-1) | (k["body"] >= 1).any(-1)
    s = sigma(P, q, (Rp, tp), P.legs.forward(q))
    need = COND + FALL * float(err["e"]) / E_FALL
    flag = bad | short.any(-1) | sing.any(-1) | ~(s >= need + SIGMA_GUARD)
    return {"flag": flag, "dq": k["dq"], "ratio": k["body"], "rigid": k["rigid"], "qb": r["q"], "Tb": Tb}
