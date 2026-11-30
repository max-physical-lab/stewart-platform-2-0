"""The plant's reads: the body poses and velocities of the current state, computed where they cannot be seen by the next step.

mj_step leaves d.xpos/xmat/cvel of the state BEFORE the integration (one step old), and the next step's
pre-step code reads them: a plate-frame load rotates by d.xmat[plate] (plant/external.py `total`), the ball's
contact by xpos/xmat (plant/hit.py). A read that refreshed them in place (the old `_sync`) therefore
moved the trajectory by whoever read, whenever (~1e-11, measured by a page frame every 0.5 ms vs none with a
tap, push or twist acting). Reads compute on a private MjData instead: the kernel always sees the poses its
own step left, so the trajectory is the same however the plant is watched.
"""

from __future__ import annotations

from typing import Any

import mujoco
import numpy as np

from kin.crank import pose_of

MM = 1e-3


class Reads:
    """Plant's reads (it has m, d, synced, center)."""

    m: Any  # Plant's MjModel, MjData (the stubs have neither)
    d: Any
    synced: bool
    center: np.ndarray  # mm, the platform center in the plate frame's pose zero
    _plate: int  # the plate body's id
    _rd: mujoco.MjData | None = None  # the scratch copy: this process's, not the snapshot's (rebuilt lazily)
    _rd_of = None  # (d.qpos, d.qvel, lag) it was made from

    def _lag(self) -> float:
        return 0.0  # s d is behind the clock (Plant: a coarse macro's)

    def __getstate__(self) -> dict:
        return {k: v for k, v in self.__dict__.items() if k not in ("_rd", "_rd_of")}  # a pickled plant leaves its scratch reads

    def view(self) -> mujoco.MjData:
        """An MjData whose body poses and velocities are those of the current qpos, qvel: `d` itself right
        after a forward (nothing stale), else a scratch copy brought up to date (and left as it is while the
        state is unchanged, so the reads of one instant share it). Within a coarse macro (plant/macro.py:
        d is `lag` s old) the copy's positions are carried to now at d's velocities (not its last step's
        acceleration too: in a resting contact it rings at the spring's period, and reads got worse)."""
        lag = self._lag()
        if self.synced and not lag:
            return self.d
        r = self._rd
        if r is None:
            r = self._rd = mujoco.MjData(self.m)
        elif (o := self._rd_of) and o[2] == lag and np.array_equal(o[1], self.d.qvel) and np.array_equal(o[0], self.d.qpos):
            return r
        r.qpos[:], r.qvel[:] = self.d.qpos, self.d.qvel
        self._rd_of = (self.d.qpos.copy(), self.d.qvel.copy(), lag)
        if lag:
            mujoco.mj_integratePos(self.m, r.qpos, r.qvel, lag)
        mujoco.mj_kinematics(self.m, r)
        mujoco.mj_comPos(self.m, r)
        mujoco.mj_comVel(self.m, r)
        return r

    def plate_frame(self) -> tuple[np.ndarray, np.ndarray]:
        """(R, origin m) of the plate body; origin = the platform center."""
        rd, pb = self.view(), self._plate  # (by id: the same rows as by name, without the name's lookup and view object)
        return rd.xmat[pb].reshape(3, 3).copy(), rd.xpos[pb].copy()

    def pose(self) -> np.ndarray:
        """Actual platform pose [mm, deg] relative to pose 0."""
        R, x = self.plate_frame()
        return pose_of(R, x / MM - self.center)
