"""The plant's reads: the body poses and velocities of the current state, computed where they cannot be seen by the next step.

mj_step leaves d.xpos/xmat/cvel of the state BEFORE the integration (one step old), and the next step's
pre-step code reads them: a plate-frame load rotates by d.xmat[plate] (balance/external.py `total`), the ball's
contact by xpos/xmat (balance/hit.py). A read that refreshed them in place (the old `_sync`) therefore
moved the trajectory by whoever read, whenever (~1e-11, measured by a page frame every 0.5 ms vs none with a
tap, push or twist acting). Reads compute on a private MjData instead: the kernel always sees the poses its
own step left, so the trajectory is the same however the plant is watched.
"""

from __future__ import annotations

import mujoco
import numpy as np

from .kin import pose_of

MM = 1e-3


class Reads:
    """Plant's reads (it has m, d, synced, center)."""

    _rd: mujoco.MjData | None = None  # the scratch copy: this process's, not the snapshot's (rebuilt lazily)

    def __getstate__(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if k != "_rd"}  # host/snapshot.py pickles the plant

    def view(self) -> mujoco.MjData:
        """An MjData whose body poses and velocities are those of the current qpos, qvel: `d` itself right
        after a forward (nothing stale), else a scratch copy brought up to date (and left as it is while the
        state is unchanged, so the reads of one instant share it)."""
        if self.synced:
            return self.d
        r = self._rd
        if r is None:
            r = self._rd = mujoco.MjData(self.m)
        elif np.array_equal(r.qpos, self.d.qpos) and np.array_equal(r.qvel, self.d.qvel):
            return r
        r.qpos[:], r.qvel[:] = self.d.qpos, self.d.qvel
        mujoco.mj_kinematics(self.m, r)
        mujoco.mj_comPos(self.m, r)
        mujoco.mj_comVel(self.m, r)
        return r

    def plate_frame(self) -> tuple[np.ndarray, np.ndarray]:
        """(R, origin m) of the plate body; origin = the platform center."""
        b = self.view().body("plate")
        return b.xmat.reshape(3, 3).copy(), b.xpos.copy()

    def pose(self) -> np.ndarray:
        """Actual platform pose [mm, deg] relative to pose 0."""
        R, x = self.plate_frame()
        return pose_of(R, x / MM - self.center)
