"""The pose of crank angles: forward kinematics from the last pose, pose 0, the far seeds and the camera's fresh pose; the legs folded past their
toggle; the camera's report on a lost pose; and what to draw when the angles close on no pose (`nearest`)."""

from __future__ import annotations

import math

import numpy as np

from host.base.rigdata import FK_SEEDS
from host.sense.campose import CameraPose
from kin.crank import ZERO, CrankIK, forward_unique

NO_POSE = "the crank angles have no platform pose"  # the reason a pose is lost, the same words every frame (host.lost; modegate reads it)
FAR_SEEDS = tuple(
    np.array(s) for s in FK_SEEDS
)  # poses FK also starts from when pose 0 and the last pose fail (host/base/rigdata.py)
FAR_S = 0.25  # host s between those while no pose is found (each failed Newton costs; by time, not ticks: a resting tick is slow)
NEAR_STEP = 0.01  # rad: nearest's angle grid
NEAR_BACKOFF = 0.97  # how far inside the closing fraction it draws


class PoseFinder:
    ik: CrankIK  # declared: use_ik assigns an untyped legs IK, and the code here reads its folded() as (pose, legs)

    def __init__(self, ik):
        self.ik = ik
        self.last = ZERO.copy()  # the last FK pose: the next one's guess
        self.folded: list[int] | None = None  # the legs on their other branch: a pose, but not one to drive from
        self._near: tuple[bytes, np.ndarray | None] | None = None  # nearest's last answer
        self.unsolved, self.far_t = (
            0,
            -math.inf,
        )  # solves in a row that found no pose; the host time of the last far seeding
        self.camera = (
            CameraPose()
        )  # the plate's pose the camera saw last (host/sense/campose.py): an FK seed while fresh, the lost report
        # _solve_seen's record of the last lost solve: the camera's pose (mm, deg), its crank angles (deg, None: not closed), its age (s)
        self.seen: dict | None = None

    def use_ik(self, ik) -> None:
        """Other legs (Host.use_ik): what was answered from the old ones is dropped."""
        self.ik = ik
        self._near, self.last = None, ZERO.copy()

    def nearest(self, q: np.ndarray) -> np.ndarray | None:
        """The pose to draw for crank angles that close on none (past the toggle: every crank straight up). Drawing only: nothing is driven
        from it, so it is a function of the angles to 0.6° alone (encoder noise must not move the picture: at the toggle the pose
        changes without bound for a tiny angle) and of no earlier call: the angles are rounded, pulled toward pose 0 to just inside the
        fraction that closes (bisected, 3% in: off the edge, where the pose still has a derivative), each solve a Newton from fixed seeds."""
        q = np.round(np.asarray(q, float) / NEAR_STEP) * NEAR_STEP
        key = q.tobytes()
        if self._near is not None and self._near[0] == key:
            return self._near[1]
        pose = self._fk_fixed(q)
        if pose is None:
            lo, hi = 0.0, 1.0
            for _ in range(20):
                mid = (lo + hi) / 2
                if self._fk_fixed(q * mid) is None:
                    hi = mid
                else:
                    lo = mid
            pose = self._fk_fixed(q * lo * NEAR_BACKOFF)
        self._near = (key, pose)
        return pose

    def _fk_fixed(self, q: np.ndarray) -> np.ndarray | None:
        """FK from pose 0 and the far seeds, Newton alone (the answer a function of q only); none: no pose closes, or two do (kin/crank.py forward_unique)."""
        try:
            return forward_unique(self.ik, q, (ZERO, *FAR_SEEDS))
        except ValueError:
            return None

    def solve(self, q, t: float) -> tuple[np.ndarray, str | None]:
        """(pose of crank angles q, None), from the last pose, else from pose 0;
        a platform with legs folded through the line of their rod (released at a
        large yaw, it falls so: 38.75° no, 45° leg 4, 54° legs 0, 2, 4) has a pose,
        but with those legs on their other branch, where the host's IK does not
        drive: (that pose, why; `folded` names them); angles with no pose on any
        branches (encoders gone wrong): (the last pose there was, why). Only the
        tick decides `lost`."""
        if not np.isfinite(q).all():  # a drive the machine has not read yet
            legs = [int(i) for i in np.flatnonzero(~np.isfinite(q))]
            return (
                self.last.copy(),
                f"no encoder reads yet from legs {legs}: the machine has no origin for them (booting, a silent leg or bus, or unpowered drives: power.fault says which)",
            )
        if self.folded is not None and (got := self.ik.folded(q, (self.last,))) is not None:  # most likely still
            return self._fold(*got)
        far = ()  # (a machine found far from pose 0, e.g. the cranks up at z 138: Newton from pose 0 does not reach it)
        if self.unsolved == 0 or t - self.far_t >= FAR_S:
            far, self.far_t = FAR_SEEDS, t
        if (
            seen := self.camera.fresh(t)
        ) is not None:  # the camera's pose first: the solution nearest it wins (assembly modes)
            return self._solve_seen(q, seen, far, t)
        why = None
        for guess in (self.last, ZERO, *far):
            try:
                self.last = self.ik.forward(q, guess)
                self.folded, self.unsolved = None, 0
                return self.last.copy(), None
            except ValueError:
                why = NO_POSE  # (the exception's numbers change every frame)
        self.unsolved += 1
        if (got := self.ik.folded(q, (self.last, ZERO))) is not None:
            return self._fold(*got)
        self.folded = None
        return self.last.copy(), why

    def _solve_seen(self, q: np.ndarray, seen: np.ndarray, far: tuple, t: float) -> tuple[np.ndarray, str | None]:
        """`solve` with a fresh camera pose `seen`: Newton from it, the last pose, pose 0 and `far`; of the distinct solutions that close,
        the one nearest `seen` (mm + deg: near a type-2 singularity several poses fit the same crank angles). Lost: the reason names the
        camera's pose and the crank angles IK gives for it (approximate, the way out's start), nothing is driven from it."""
        sols: list[np.ndarray] = []
        why = None
        for guess in (seen, self.last, ZERO, *far):
            try:
                x = self.ik.forward(q, guess)
            except ValueError:
                why = NO_POSE  # (the exception's numbers change every frame)
                continue
            if not any(np.abs(x - y).max() < 1e-6 for y in sols):
                sols.append(x)
        if sols:

            def dist(x: np.ndarray) -> float:  # mm + deg: the FK's own units (kin/crank.py)
                return float(np.linalg.norm(x[:3] - seen[:3]) + np.linalg.norm(x[3:] - seen[3:]))

            self.last = min(sols, key=dist)
            self.folded, self.unsolved = None, 0
            return self.last.copy(), None
        self.unsolved += 1
        if (got := self.ik.folded(q, (self.last, ZERO))) is not None:
            return self._fold(*got)
        self.folded = None
        q_seen, ok = self.ik.reach(seen, self.last)
        age = self.camera.age(t) or 0.0
        self.seen = {
            "pose": [round(float(v), 3) for v in seen],  # (mm, deg)
            "q_deg": [round(math.degrees(a), 3) if k else None for a, k in zip(q_seen, ok, strict=True)],
            "age": round(age, 3),
        }
        angles = (
            f"approximately {', '.join(f'{a:.2f}' for a in self.seen['q_deg'])} deg"
            if ok.all()
            else "not reachable by every leg"
        )
        why = f"{why}; the camera saw the plate at {', '.join(f'{v:.2f}' for v in seen[:3])} mm, {', '.join(f'{v:.2f}' for v in seen[3:])} deg ({age:.2f} s ago), whose crank angles are {angles}"
        return self.last.copy(), why

    def _fold(self, pose, legs: list[int]) -> tuple[np.ndarray, str]:
        self.last, self.folded = pose, legs
        which = f"legs {', '.join(map(str, legs))} are" if len(legs) > 1 else f"leg {legs[0]} is"
        return pose.copy(), (
            f"{which} folded through the line of the rod (the crank past its toggle: the other IK "
            "branch); the host drives each leg on its pose-0 branch, not from there: lift the "
            "platform back by hand (simulation: Reset)"
        )
