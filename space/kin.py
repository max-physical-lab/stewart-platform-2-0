"""Platform kinematics: pose -> every leg's joint vector and body transforms
(the port of the former JS web/kin: math.js, leg.js, platform.js), vectorized over the six
legs (and over a batch of poses where they start from one state).

Pose = [x, y, z mm, roll, pitch, yaw deg] relative to zero (level plate,
every crank at its CAD angle), rotating about the centroid of the six upper
gimbal centers: R = Rz(yaw)·Ry(pitch)·Rx(roll). A transform is (R 3×3, t 3).

Each leg is a 6R chain A Rc R1 Rr R2 R3 in product-of-exponentials form:
body k moves by T_k(q) = screw(J1,q1)·…·screw(Jk,qk). IK is closed-form:
A from the RUS distance equation (two branches, kept by name: home's), the
lower U-joint aims the rod (Paden–Kahan 2), the upper gimbal matches the
plate (PK2 + PK1), each nearest the previous q. Rigid bodies (crank …
mount) and the derived rod length and pivot come from the joint points, not
from rounded file values (exact closure).
"""

from __future__ import annotations

import numpy as np

from . import ik, ikpose

DEG = np.pi / 180
ZERO = np.zeros(6)
MAX_JOINT_STEP, MAX_DEPTH = 20 * DEG, 10  # a step that jumps a joint more is halved


def wrap(x):
    return np.arctan2(np.sin(x), np.cos(x))


def rot(w, q):
    """Rodrigues: rotation by q (rad, shape S) about unit axes w (S×3) -> S×3×3."""
    w, q = np.asarray(w, float), np.asarray(q, float)
    x, y, z = np.moveaxis(np.broadcast_to(w, q.shape + (3,)), -1, 0)
    c, s = np.cos(q), np.sin(q)
    v = 1 - c
    return np.stack([np.stack([c + x * x * v, x * y * v - z * s, x * z * v + y * s], -1),
                     np.stack([y * x * v + z * s, c + y * y * v, y * z * v - x * s], -1),
                     np.stack([z * x * v - y * s, z * y * v + x * s, c + z * z * v], -1)], -2)


def mv(R, v):
    return np.einsum("...ij,...j->...i", R, v)


def compose(A, B):
    return A[0] @ B[0], mv(A[0], B[1]) + A[1]


def apply(T, x):
    return mv(T[0], x) + T[1]


def screw(p, w, q):
    """Rotation by q about the line through p along unit w -> (R, t)."""
    R = rot(w, q)
    return R, p - mv(R, p)


def rot_dist(A, B):
    """Angle (rad) between rotations A and B (atan2 form: exact near 0)."""
    M = A @ np.swapaxes(B, -1, -2)
    s = np.sqrt((M[..., 2, 1] - M[..., 1, 2]) ** 2 + (M[..., 0, 2] - M[..., 2, 0]) ** 2
                + (M[..., 1, 0] - M[..., 0, 1]) ** 2) / 2
    return np.arctan2(s, (M[..., 0, 0] + M[..., 1, 1] + M[..., 2, 2] - 1) / 2)


def pose_T(pose, center):
    """Pose(s) (…×6) about `center` -> (R …×3×3, t …×3)."""
    pose = np.asarray(pose, float)
    flat = np.ascontiguousarray(pose.reshape(-1, 6))
    R, t = np.empty((len(flat), 3, 3)), np.empty((len(flat), 3))
    ikpose.pose_T(flat, np.asarray(center, float), R, t)
    return R.reshape(pose.shape[:-1] + (3, 3)), t.reshape(pose.shape[:-1] + (3,))


def euler_of(R):
    """[roll, pitch, yaw] (deg) of R = Rz·Ry·Rx."""
    p = -np.arcsin(np.clip(R[..., 2, 0], -1, 1))
    return np.stack([np.arctan2(R[..., 2, 1], R[..., 2, 2]), p, np.arctan2(R[..., 1, 0], R[..., 0, 0])], -1) / DEG


def _dot(a, b):
    return np.einsum("...i,...i->...", a, b)


def bearing(leg: dict, j: int) -> np.ndarray:
    """Joint j's bearing center on its axis (rig leg, CAD): the joint's point,
    but A's is the pivot (lower projected onto A's axis, as Legs.pivot): A's
    point is its axis's foot nearest the origin (twin/features.py), ~163 mm
    from the hub."""
    J = leg["joints"][j]
    p = np.asarray(J["point"], float)
    if j:
        return p
    w = np.asarray(J["dir"], float) / np.linalg.norm(J["dir"])
    return p + w * float(np.dot(np.asarray(leg["lower"], float) - p, w))


class Legs:
    """The six legs, solved together (arrays over legs, last axis per joint)."""

    def __init__(self, rig: dict):
        self.P = np.array([[j["point"] for j in g["joints"]] for g in rig["legs"]], float)  # 6×6×3
        W = np.array([[j["dir"] for j in g["joints"]] for g in rig["legs"]], float)
        self.W = W / np.linalg.norm(W, axis=-1, keepdims=True)
        self.lower = np.array([g["lower"] for g in rig["legs"]], float)
        self.upper = np.array([g["upper"] for g in rig["legs"]], float)
        self.d0 = (self.upper - self.lower) / np.linalg.norm(self.upper - self.lower, axis=-1, keepdims=True)
        self.rod = np.linalg.norm(self.upper - self.lower, axis=-1)
        A, Aw = self.P[:, 0], self.W[:, 0]
        self.pivot = A + Aw * _dot(self.lower - A, Aw)[:, None]
        r0 = self.lower - self.pivot
        self.c = np.linalg.norm(r0, axis=-1)
        self.e1 = r0 / self.c[:, None]
        self.e2 = np.cross(Aw, self.e1)
        x = np.array([1.0, 0, 0])
        self.ref = np.where((np.abs(self.W[:, 5] @ x) < 0.9)[:, None], x, [0.0, 1, 0])

    def _args(self):
        return (self.P, self.W, self.lower, self.upper, self.d0, self.rod, self.pivot, self.c,
                self.e1, self.e2, self.ref)

    def forward(self, q):
        """Joint vectors (…×6 legs×6) -> body transforms (R …×6×6×3×3, t …×6×6×3)."""
        q = np.asarray(q, float)
        flat = np.ascontiguousarray(q.reshape(-1, 6, 6))
        R, t = np.empty(flat.shape[:2] + (6, 3, 3)), np.empty(flat.shape[:2] + (6, 3))
        ik.forward_legs(self.P, self.W, flat, R, t)
        return R.reshape(q.shape[:-1] + (6, 3, 3)), t.reshape(q.shape[:-1] + (6, 3))

    def gimbal(self, low, Tt, prev):
        """The upper gimbals taking each rod, set by its lower joints low
        (6×3: A, Rc, R1), to the mount at Tt (R 6×3×3, t 6×3), nearest prev
        (6×6) -> (q 6×6, ok 6). A simulated leg's own low, closed within its
        softness, is placed as it is (balance/contacts.py)."""
        q, ok = np.empty((6, 6)), np.empty(6, np.bool_)
        ik.gimbals(self.P, self.W, self.ref, np.ascontiguousarray(low, float), np.ascontiguousarray(Tt[0], float),
                   np.ascontiguousarray(prev, float), q, ok)
        return q, ok

    def solve(self, Tt, prev, branch):
        """Mount bodies at Tt (R …×6×3×3, t …×6×3) from joint vectors prev
        (…×6×6) on the crank branches `branch` (6, ±1; None: the nearest)
        -> dict of arrays: q, ok, branch, flip (fresh q; where not ok, q is prev),
        res …×6×3: each leg's reach residuals on its branch (space/reach.py's)."""
        lead = Tt[1].shape[:-2]
        B = int(np.prod(lead))
        Rt = np.ascontiguousarray(np.broadcast_to(Tt[0], lead + (6, 3, 3)).reshape(B, 6, 3, 3))
        tt = np.ascontiguousarray(np.broadcast_to(Tt[1], lead + (6, 3)).reshape(B, 6, 3))
        pv = np.ascontiguousarray(np.broadcast_to(prev, lead + (6, 6)).reshape(B, 6, 6), float)
        br = np.zeros(6, np.int64) if branch is None else np.asarray(branch, np.int64)
        q, ok = np.empty((B, 6, 6)), np.empty((B, 6), np.bool_)
        out, flip, res = np.empty((B, 6), np.int64), np.empty((B, 6), np.bool_), np.empty((B, 6, 3))
        ik.solve_legs(*self._args(), Rt, tt, pv, br, q, ok, out, flip, res)
        return {"q": q.reshape(lead + (6, 6)), "ok": ok.reshape(lead + (6,)),
                "branch": out.reshape(lead + (6,)), "flip": flip.reshape(lead + (6,)), "res": res.reshape(lead + (6, 3))}


def farthest(points, point, axis) -> float:
    """Farthest of points (n×3) from the line through point along axis (0 for none)."""
    if not len(points):
        return 0.0
    p, w = np.asarray(point, float), np.asarray(axis, float) / np.linalg.norm(axis)
    v = np.asarray(points, float) - p
    return float(np.linalg.norm(v - (v @ w)[:, None] * w, axis=1).max())
