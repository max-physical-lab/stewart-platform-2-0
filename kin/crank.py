"""Pose <-> crank angles in Python for the host: the platform's crank solve (space/tracked_platform.py), and FK.

Pose = [x, y, z mm, roll, pitch, yaw deg] relative to pose 0 (零位), rotating about
the platform center: R = Rz(yaw)·Ry(pitch)·Rx(roll) (as space/legkin.py).
Only the crank angle is needed to drive a leg; it is space/ik.py's crank
solve (the RUS distance equation, two branches; each leg keeps the branch it
has at pose 0, by name, as space/tracked_platform.py does). Angles are the
platform's q[0], i.e. the MJCF A joint's
qpos: 0 at pose 0 (the crank at its CAD angle). tests/test_balance_parts.py
pins it to space/tracked_platform.py.

`forward` inverts it (crank angles -> pose: what the host reads from the
encoders), by Newton on the IK with the exact Jacobian (implicit differentiation
of the leg equation, kin/crankkernel.py fill_jacobian). Nothing is cached between
calls: forward is a function of (q, guess) only.

The crank solve, the Jacobian and the Newton iterations run as compiled kernels
(kin/crankkernel.py); this file keeps the bookkeeping: the folded legs, the errors.
"""

from __future__ import annotations


from collections.abc import Sequence
from typing import Protocol

import numpy as np
from numpy.typing import ArrayLike

from . import crankkernel as KK
from .crankkernel import DEG
from core.angle import wrap

ZERO = np.zeros(6)  # pose 0 (零位): the coordinate origin, not the rest pose (motion_space JSON home)


def pose_rotation(roll: float, pitch: float, yaw: float) -> np.ndarray:
    """deg -> R = Rz(yaw)·Ry(pitch)·Rx(roll): the kernel's rpy_matrix, the one forward of the convention."""
    return np.array(KK.rpy_matrix(float(roll), float(pitch), float(yaw))).reshape(3, 3)


def euler_rates(roll: float, pitch: float, yaw: float) -> np.ndarray:
    """E (deg in): world angular velocity = E·(roll, pitch, yaw rates)."""
    cp, sp, cy, sy = np.cos(pitch * DEG), np.sin(pitch * DEG), np.cos(yaw * DEG), np.sin(yaw * DEG)
    return np.array([[cy * cp, -sy, 0], [sy * cp, cy, 0], [-sp, 0, 1.0]])


def euler_of(R) -> np.ndarray:
    """(…×3×3) R = Rz·Ry·Rx -> [roll, pitch, yaw] (…×3, deg): the one inverse of pose_rotation (the kernel's euler_rpy)."""
    R = np.asarray(R, float)
    out = [KK.euler_rpy(np.ascontiguousarray(m)) for m in R.reshape(-1, 3, 3)]
    return np.array(out, float).reshape(R.shape[:-2] + (3,))


def pose_of(R: np.ndarray, offset_mm) -> np.ndarray:
    """Inverse of pose_rotation plus the center's offset: the pose [mm, deg]."""
    return np.array([*offset_mm, *euler_of(R)])


SAME_POSE = 1e-3  # mm and deg: two Newton answers this close are one pose (each converges to ~1e-8; two assembly modes stand mm apart)


class Forward(Protocol):
    """Any kinematics with Newton FK from a guess (CrankIK, kin.lash's): what `forward_unique` tries its starts with."""

    def forward(self, q: np.ndarray, guess: np.ndarray, /) -> np.ndarray: ...


def forward_unique(ik: Forward, q: ArrayLike, starts: Sequence[ArrayLike]) -> np.ndarray:
    """The one pose crank angles q close, Newton (`ik.forward`: any kinematics) from every one of `starts`: a function of q and the starts alone.
    ValueError: no start converges, or two converge on different poses (two assembly modes close q on the same leg branches: the reads alone do
    not say which, so neither is taken; #1093: sampled, every such q lay past the task workspace, as far as 17° of tilt or 34 mm aside)."""
    q = np.asarray(q, float)
    got: list[np.ndarray] = []
    for start in starts:
        try:
            pose = ik.forward(q, np.asarray(start, float))
        except ValueError:
            continue
        if got and np.abs(pose - got[0]).max() > SAME_POSE:
            raise ValueError(
                f"FK is ambiguous for q = {list(q)}: two poses close it ({list(np.round(got[0], 2))} and {list(np.round(pose, 2))})"
            )
        got.append(pose)
    if not got:
        raise ValueError(f"FK did not converge for q = {list(q)} from any of {len(starts)} starts")
    return got[0]


class CrankIK:
    """Crank angles (rad) of every leg for a pose, on each leg's pose-0 branch.
    All legs at once: row i of each array is leg i."""

    def __init__(self, rig: dict):
        self.center = np.asarray(rig["platform"]["center"], float)
        w, pivot, e1, c, rod, upper = [], [], [], [], [], []
        for g in rig["legs"]:
            a = g["joints"][0]
            p, wi = np.asarray(a["point"], float), np.asarray(a["dir"], float)
            wi = wi / np.linalg.norm(wi)
            lower, up = np.asarray(g["lower"], float), np.asarray(g["upper"], float)
            pivot.append(p + wi * ((lower - p) @ wi))
            r0 = lower - pivot[-1]
            c.append(np.linalg.norm(r0))
            w.append(wi)
            e1.append(r0 / c[-1])
            rod.append(np.linalg.norm(up - lower))  # derived, as space/legkin.py
            upper.append(np.asarray(g["mount"]["R"]) @ up + g["mount"]["t"])
        self.w, self.pivot, self.e1 = np.array(w), np.array(pivot), np.array(e1)
        self.e2 = np.cross(self.w, self.e1)
        self.c, self.rod, self.upper = np.array(c), np.array(rod), np.array(upper)
        self.n = len(c)
        self._K = np.ascontiguousarray(np.column_stack([self.upper, self.pivot, self.e1, self.e2, self.c, self.rod]))
        # pose 0: the branch nearest the CAD crank angle (q = 0), as space/legkin.py
        self.branch = np.abs(self.candidates(ZERO)[0]).argmin(0)

    def candidates(self, pose) -> tuple[np.ndarray, np.ndarray]:
        """((2, legs) crank angles [base − d, base + d], ok per leg)."""
        return KK.candidates(np.ascontiguousarray(pose, float), self.center, self._K)

    def reach(self, pose, prev=None, branch=None) -> tuple[np.ndarray, np.ndarray]:
        """(crank angles, ok per leg); a leg that cannot close keeps prev (NaN without).
        branch: each leg's (0 | 1), None: its pose-0 one."""
        keep = np.full(self.n, np.nan) if prev is None else np.asarray(prev, float)
        return KK.reach(
            np.ascontiguousarray(pose, float), self.center, self._K, self._sel(branch), np.ascontiguousarray(keep)
        )

    def reach_many(self, poses, branch=None) -> tuple[np.ndarray, np.ndarray]:
        """`reach` (no prev) at every pose of poses (m, 6) in one compiled loop: (crank angles (m, legs), ok (m, legs)); the same kernel, the same bits."""
        P = np.ascontiguousarray(poses, float).reshape(-1, 6)
        q, ok = np.empty((len(P), self.n)), np.empty((len(P), self.n), np.bool_)
        KK.fill_reach_many(P, self.center, self._K, self._sel(branch), q, ok)
        return q, ok

    def _sel(self, branch) -> np.ndarray:
        return self.branch if branch is None else np.ascontiguousarray(branch, np.int64)

    def solve(self, pose, prev=None, branch=None) -> np.ndarray:
        """pose -> crank angles; raises ValueError where a leg cannot close."""
        q, ok = self.reach(pose, prev, branch)
        if not ok.all():
            raise ValueError(f"pose {list(pose)} out of reach (leg {', '.join(map(str, np.where(~ok)[0]))})")
        return q

    def jacobian(self, pose, branch=None) -> np.ndarray:
        """dq/dx (rad per pose unit: mm, deg) at pose, exact: implicit differentiation of the leg equation
        (kin/crankkernel.py fill_jacobian); raises ValueError where a leg cannot close."""
        J, ok = KK.jacobian(np.ascontiguousarray(pose, float), self.center, self._K, self._sel(branch))
        if not ok:
            raise ValueError(f"pose {list(pose)} out of reach")
        return J

    def forward(self, q, guess=ZERO, tol: float = 1e-10, iters: int = 12) -> np.ndarray:
        """Crank angles -> pose: Newton from `guess` with the analytic Jacobian. A function of (q, guess) only:
        the same inputs give the same bits whatever was called before (no cache). Raises if it does not converge."""
        x = self._newton(np.asarray(q, float), guess, tol, iters)
        if x is None:
            raise ValueError(f"FK did not converge for q = {list(np.asarray(q, float))}")
        return x

    def folded(self, q, guesses, tol: float = 1e-10, steps: int = 40):
        """FK of a platform with legs folded through the line of their rod (the crank past
        its toggle, on the leg's other branch, which `forward` does not search): damped
        Newton from each guess, each leg on the branch its crank angle q is nearest at the
        iterate (pose 0 to a 54° collapse: 8 steps). (pose, the legs off their pose-0
        branch) if it converges with some off, else None (no pose fits q on any branches)."""
        q = np.asarray(q, float)
        for guess in guesses:
            x = np.array(guess, float)
            for _ in range(steps):
                cands, ok = self.candidates(x)
                if not ok.all():
                    break
                branch = np.abs(wrap(cands - q)).argmin(0)
                if np.abs(wrap(q - cands[branch, np.arange(self.n)])).max() < tol:
                    off = np.flatnonzero(branch != self.branch)
                    return (x, [int(i) for i in off]) if len(off) else None
                x = self._step(q, x, branch)
                if x is None:
                    break
        return None

    def _step(self, q, x, branch) -> np.ndarray | None:
        """One damped Newton step toward q on `branch` (halved until it stays in the workspace)."""
        try:
            dx = np.linalg.solve(self.jacobian(x, branch), wrap(q - self.solve(x, q, branch)))
        except (ValueError, np.linalg.LinAlgError):
            return None
        for _ in range(8):
            try:
                self.solve(x + dx, q, branch)
                return x + dx
            except ValueError:
                dx = dx / 2
        return None

    def _newton(self, q, guess, tol: float, iters: int, branch=None) -> np.ndarray | None:
        """Newton on the pose-0 branches (or `branch`) with the analytic Jacobian; None if it stalls or leaves the workspace."""
        status, x = KK.newton(
            np.ascontiguousarray(q, float),
            np.ascontiguousarray(guess, float),
            tol,
            iters,
            self._sel(branch),
            self.center,
            self._K,
        )
        return x if status == 0 else None
