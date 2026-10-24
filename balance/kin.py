"""Pose <-> crank angles in Python for the host: the platform's crank solve (space/platform.py), and FK.

Pose = [x, y, z mm, roll, pitch, yaw deg] relative to pose 0 (零位), rotating about
the platform center: R = Rz(yaw)·Ry(pitch)·Rx(roll) (web/shared/kin/math.js poseT).
Only the crank angle is needed to drive a leg; it is space/ik.py's crank
solve (the RUS distance equation, two branches; each leg keeps the branch it
has at pose 0, by name, as space/platform.py does). Angles are the
platform's q[0], i.e. the MJCF A joint's
qpos: 0 at pose 0 (the crank at its CAD angle). tests/test_balance_parts.py
pins it to space/platform.py.

`forward` inverts it (crank angles -> pose: what the host reads from the
encoders), by Newton on the IK with a finite-difference Jacobian.

The crank solve and the Newton iterations run as compiled kernels
(balance/kinkernel.py), bit for bit what the numpy of this file's history
computed (tests/test_kin_kernel.py); this file keeps the bookkeeping: the
cached Jacobians, the folded legs, the errors.
"""

from __future__ import annotations

import math

import numpy as np

from . import kinkernel as KK
from .kinkernel import DEG, FD_STEP

ZERO = np.zeros(6)  # pose 0 (零位): the coordinate origin, not the rest pose (motion_space.json home)
FK_STEP = [FD_STEP] * 6  # pose units (mm, deg): the Jacobian's central difference
_NO_J = np.zeros((6, 6))  # the chord Jacobian of a Newton iteration (unused)


def pose_rotation(roll: float, pitch: float, yaw: float) -> np.ndarray:
    """deg -> R = Rz(yaw)·Ry(pitch)·Rx(roll). (math's cos, sin: numpy's on a scalar, bit for bit (3·10⁵
    samples), at a third of the cost: 2.2 calls a host tick in Balance.)"""
    r, p, y = roll * DEG, pitch * DEG, yaw * DEG
    cr, sr, cp, sp, cy, sy = math.cos(r), math.sin(r), math.cos(p), math.sin(p), math.cos(y), math.sin(y)
    return np.array([[cy * cp, cy * sp * sr - sy * cr, cy * sp * cr + sy * sr],
                     [sy * cp, sy * sp * sr + cy * cr, sy * sp * cr - cy * sr],
                     [-sp, cp * sr, cp * cr]])


def euler_rates(roll: float, pitch: float, yaw: float) -> np.ndarray:
    """E (deg in): world angular velocity = E·(roll, pitch, yaw rates)."""
    cp, sp, cy, sy = np.cos(pitch * DEG), np.sin(pitch * DEG), np.cos(yaw * DEG), np.sin(yaw * DEG)
    return np.array([[cy * cp, -sy, 0], [sy * cp, cy, 0], [-sp, 0, 1.0]])


def pose_of(R: np.ndarray, offset_mm) -> np.ndarray:
    """Inverse of pose_rotation plus the center's offset: the pose [mm, deg]."""
    pitch = np.arcsin(np.clip(-R[2, 0], -1, 1))
    roll, yaw = np.arctan2(R[2, 1], R[2, 2]), np.arctan2(R[1, 0], R[0, 0])
    return np.array([*offset_mm, roll / DEG, pitch / DEG, yaw / DEG])


def _wrap(x):
    return np.arctan2(np.sin(x), np.cos(x))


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
            rod.append(np.linalg.norm(up - lower))  # derived, as web/kin
            upper.append(np.asarray(g["mount"]["R"]) @ up + g["mount"]["t"])
        self.w, self.pivot, self.e1 = np.array(w), np.array(pivot), np.array(e1)
        self.e2 = np.cross(self.w, self.e1)
        self.c, self.rod, self.upper = np.array(c), np.array(rod), np.array(upper)
        self.n = len(c)
        self._K = np.ascontiguousarray(np.column_stack([self.upper, self.pivot, self.e1, self.e2, self.c, self.rod]))
        self._fk_J = None  # the last Newton Jacobian (forward)
        self._fold = None  # (branch, Jacobian) of the last folded FK: the next one's chord
        # pose 0: the branch nearest the CAD crank angle (q = 0), as web/kin
        self.branch = np.abs(self._candidates(ZERO)[0]).argmin(0)

    def _candidates(self, pose) -> tuple[np.ndarray, np.ndarray]:
        """((2, legs) crank angles [base − d, base + d], ok per leg)."""
        return KK.candidates(np.ascontiguousarray(pose, float), self.center, self._K)

    def reach(self, pose, prev=None, branch=None) -> tuple[np.ndarray, np.ndarray]:
        """(crank angles, ok per leg); a leg that cannot close keeps prev (NaN without).
        branch: each leg's (0 | 1), None: its pose-0 one."""
        keep = np.full(self.n, np.nan) if prev is None else np.asarray(prev, float)
        return KK.reach(np.ascontiguousarray(pose, float), self.center, self._K, self._sel(branch), np.ascontiguousarray(keep))

    def _sel(self, branch) -> np.ndarray:
        return self.branch if branch is None else np.ascontiguousarray(branch, np.int64)

    def solve(self, pose, prev=None, branch=None) -> np.ndarray:
        """pose -> crank angles; raises ValueError where a leg cannot close."""
        q, ok = self.reach(pose, prev, branch)
        if not ok.all():
            raise ValueError(f"pose {list(pose)} out of reach (leg {', '.join(map(str, np.where(~ok)[0]))})")
        return q

    def jacobian(self, pose, prev=None, branch=None) -> np.ndarray:
        """dq/dx (rad per pose unit: mm, deg), central differences (prev: reach's fallback)."""
        cols = []
        for k, h in enumerate(FK_STEP):
            dx = np.zeros(6)
            dx[k] = h
            cols.append((self.solve(pose + dx, prev, branch) - self.solve(pose - dx, prev, branch)) / (2 * h))
        return np.array(cols).T

    def forward(self, q, guess=ZERO, tol: float = 1e-10, iters: int = 12, chord: bool = True) -> np.ndarray:
        """Crank angles -> pose from `guess`: the chord method on the last
        Newton Jacobian (one IK per iteration; the encoders move little
        between calls: the cache changes the cost, and the result within tol),
        Newton if that stalls or leaves the workspace; raises if neither converges.
        chord=False: Newton alone, the result a function of (q, guess) only, not of
        the calls before (host/level.py: the tick's and the planner worker's copies agree)."""
        q = np.asarray(q, float)
        x = None if self._fk_J is None or not chord else self._newton(q, guess, tol, iters, self._fk_J)
        x = self._newton(q, guess, tol, iters, None) if x is None else x
        if x is None:
            raise ValueError(f"FK did not converge for q = {list(q)}")
        return x

    def folded(self, q, guesses, tol: float = 1e-10, steps: int = 40):
        """FK of a platform with legs folded through the line of their rod (the crank past
        its toggle, on the leg's other branch, which `forward` does not search): damped
        Newton from each guess, each leg on the branch its crank angle q is nearest at the
        iterate (pose 0 to a 54° collapse: 8 steps). (pose, the legs off their pose-0
        branch) if it converges with some off, else None (no pose fits q on any branches)."""
        q = np.asarray(q, float)
        if self._fold is not None:  # still folded, most likely: chord steps from the first guess (a few IK)
            branch, J = self._fold
            x = self._newton(q, guesses[0], tol, 12, J, branch)
            if x is not None:
                return x, [int(i) for i in np.flatnonzero(branch != self.branch)]
        for guess in guesses:
            x = np.array(guess, float)
            for _ in range(steps):
                cands, ok = self._candidates(x)
                if not ok.all():
                    break
                branch = np.abs(_wrap(cands - q)).argmin(0)
                if np.abs(_wrap(q - cands[branch, np.arange(self.n)])).max() < tol:
                    off = np.flatnonzero(branch != self.branch)
                    self._fold = (branch, self.jacobian(x, q, branch)) if len(off) else None
                    return (x, [int(i) for i in off]) if len(off) else None
                x = self._step(q, x, branch)
                if x is None:
                    break
        self._fold = None
        return None

    def _step(self, q, x, branch) -> np.ndarray | None:
        """One damped Newton step toward q on `branch` (halved until it stays in the workspace)."""
        try:
            dx = np.linalg.solve(self.jacobian(x, q, branch), _wrap(q - self.solve(x, q, branch)))
        except (ValueError, np.linalg.LinAlgError):
            return None
        for _ in range(8):
            try:
                self.solve(x + dx, q, branch)
                return x + dx
            except ValueError:
                dx = dx / 2
        return None

    def _newton(self, q, guess, tol: float, iters: int, J, branch=None) -> np.ndarray | None:
        """Chord iterations on J, or Newton (J None); None if it stalls or leaves the workspace."""
        chord = J is not None
        status, x, Jx, done, fail = KK.newton(
            np.ascontiguousarray(q, float), np.ascontiguousarray(guess, float), tol, iters,
            np.ascontiguousarray(J, float) if chord else _NO_J, chord, self._sel(branch), self.center, self._K)
        if done and branch is None:  # the last Jacobian Newton computed, even if it then failed
            self._fk_J = Jx
        if status == 2:  # a Jacobian pose out of reach: solve raises as it always has
            self.solve(fail, q, branch)
            raise AssertionError(f"balance/kinkernel.py: pose {list(fail)} out of reach, balance/kin.py solve closes it")
        return x if status == 0 else None
