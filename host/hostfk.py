"""Host's forward kinematics: the platform pose the encoders' crank angles say, and what to draw when they close on none.

A mixin of `Host` (host/host.py): it reads `ik`, `enc`, `_fk`, `folded`, `_unsolved`, `_near`, which `Host.__init__` sets.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import numpy as np

from balance.kin import ZERO, CrankIK

if TYPE_CHECKING:
    from .host import Reading

FAR_SEEDS = tuple(np.array([0, 0, z, 0, 0, 0.0]) for z in (40, 80, 120, 138))  # poses FK also starts from when pose 0 and the last pose fail
FAR_EVERY = 200  # ticks between those (800 Hz: 4 a second; each failed Newton costs)
NEAR_STEP = 0.01  # rad: nearest_pose's angle grid
NEAR_BACKOFF = 0.97  # how far inside the closing fraction it draws


class FkMixin:
    ik: CrankIK
    enc: Reading | None
    _fk: np.ndarray
    folded: list[int] | None
    _unsolved: int
    _near: tuple[bytes, np.ndarray | None] | None

    def nearest_pose(self, q: np.ndarray) -> np.ndarray | None:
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
        """FK from pose 0 and the far seeds, Newton alone (the answer a function of q only); none: no pose closes."""
        for guess in (ZERO, *FAR_SEEDS):
            try:
                return self.ik.forward(q, guess, chord=False)
            except ValueError:
                pass
        return None

    def _solve(self, q) -> tuple[np.ndarray, str | None]:
        """(pose of crank angles q, None), from the last pose, else from pose 0;
        a platform with legs folded through the line of their rod (released at a
        large yaw, it falls so: 38.75° no, 45° leg 4, 54° legs 0, 2, 4) has a pose,
        but with those legs on their other branch, where the host's IK does not
        drive: (that pose, why; `folded` names them); angles with no pose on any
        branches (encoders gone wrong): (the last pose there was, why). Only the
        tick decides `lost`."""
        if not np.isfinite(q).all():  # a drive the machine has not read yet
            return self._fk.copy(), "no encoder reads yet: the machine has no origins (booting, or its boot failed)"
        if self.folded is not None and (got := self.ik.folded(q, (self._fk,))) is not None:  # most likely still
            return self._fold(*got)
        why = None
        far = FAR_SEEDS if self._unsolved % FAR_EVERY == 0 else ()  # (a machine found far from pose 0, e.g. the cranks up at z 138: Newton from pose 0 does not reach it)
        for guess in (self._fk, ZERO, *far):
            try:
                self._fk = self.ik.forward(q, guess)
                self.folded, self._unsolved = None, 0
                return self._fk.copy(), None
            except ValueError as e:
                why = f"the crank angles have no platform pose ({e})"
        self._unsolved += 1
        if (got := self.ik.folded(q, (self._fk, ZERO))) is not None:
            return self._fold(*got)
        self.folded = None
        return self._fk.copy(), why

    def _fold(self, pose, legs: list[int]) -> tuple[np.ndarray, str]:
        self._fk, self.folded = pose, legs
        which = f"legs {', '.join(map(str, legs))} are" if len(legs) > 1 else f"leg {legs[0]} is"
        return pose.copy(), (f"{which} folded through the line of the rod (the crank past its toggle: the other IK "
                             "branch); the host drives each leg on its pose-0 branch, not from there: lift the "
                             "platform back by hand (simulation: Reset)")

    def fk(self, q) -> np.ndarray:
        """Pose of crank angles q (None: pose 0; no pose: the last there was)."""
        return ZERO.copy() if q is None else self._solve(q)[0]
