"""The plant's reads: the body poses and velocities of the current state, computed where they cannot be seen by the next step, and
the ball's state read from them (`Reads.ball_state`, plant/ballworld.py's ball in the plate frame).

mj_step leaves d.xpos/xmat/cvel of the state BEFORE the integration (one step old), and the next step's
pre-step code reads them: a plate-frame load rotates by d.xmat[plate] (plant/loads.py `total`), the ball's
contact by xpos/xmat (plant/hit.py). A read that refreshed them in place (the old `_sync`) therefore
moved the trajectory by whoever read, whenever (~1e-11, measured by a page frame every 0.5 ms vs none with a
tap, push or twist acting). Reads compute on a private MjData instead: the kernel always sees the poses its
own step left, so the trajectory is the same however the plant is watched.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

import mujoco
import numpy as np

from kin.crank import pose_of
from core.units import MM

if TYPE_CHECKING:
    from hw.ball import Ball
    from plant.macro import Macro


class Reads:
    """Plant's reads. Owns the scratch copy and `synced`: whether d's body poses are those of its qpos now. Plant marks it
    stale after every step or write to qpos/qvel and fresh after a forward (`mark_stale`, `mark_synced`)."""

    _rd: mujoco.MjData | None = None  # the scratch copy: this process's, not the snapshot's (rebuilt lazily)
    _rd_of = None  # (d.qpos, d.qvel, lag) it was made from
    _ballids: tuple | None = None  # the ball's and plate's addresses (`_ball_ids`), looked up on first use

    def __init__(
        self,
        m: mujoco.MjModel,
        d: mujoco.MjData,
        mr: Macro,
        plate: int,
        center: np.ndarray,
        plate_top: float,
        ball: Ball | None,
    ):
        """m, d: Plant's, shared (read only here). mr: its macro (plant/macro.py: d is `lag` s behind the clock within one).
        plate: the plate body's id. center: mm, the platform center in the plate frame's pose zero. plate_top: mm above the
        plate body origin. ball: the ball (None: no ball, ball_state raises)."""
        self.m, self.d, self.mr = m, d, mr
        self._plate, self.center, self.plate_top, self.ball = plate, center, plate_top, ball
        self.synced = False

    def mark_stale(self) -> None:
        """d's body poses are not those of its qpos now (a step, or a write to qpos or qvel)."""
        self.synced = False

    def mark_synced(self) -> None:
        """d's body poses are those of its qpos (a forward just ran)."""
        self.synced = True

    def __getstate__(self) -> dict:
        return {
            k: v for k, v in self.__dict__.items() if k not in ("_rd", "_rd_of")
        }  # a pickled plant leaves its scratch reads

    def view(self) -> mujoco.MjData:
        """An MjData whose body poses and velocities are those of the current qpos, qvel: `d` itself right
        after a forward (nothing stale), else a scratch copy brought up to date (and left as it is while the
        state is unchanged, so the reads of one instant share it). Within a coarse macro (plant/macro.py:
        d is `lag` s old) the copy's positions are carried to now at d's velocities (not its last step's
        acceleration too: in a resting contact it rings at the spring's period, and reads got worse)."""
        lag = self.mr.lag()
        if self.synced and not lag:
            return self.d
        r = self._rd
        if r is None:
            r = self._rd = mujoco.MjData(self.m)
        elif (
            (o := self._rd_of)
            and o[2] == lag
            and np.array_equal(o[1], self.d.qvel)
            and np.array_equal(o[0], self.d.qpos)
        ):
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
        rd, pb = (
            self.view(),
            self._plate,
        )  # (by id: the same rows as by name, without the name's lookup and view object)
        return rd.xmat[pb].reshape(3, 3).copy(), rd.xpos[pb].copy()

    def pose(self) -> np.ndarray:
        """Actual platform pose [mm, deg] relative to pose 0."""
        R, x = self.plate_frame()
        return pose_of(R, x / MM - self.center)

    def _ball_ids(self) -> tuple:
        """(ball qpos, ball dof, ball body, plate body) addresses: the name lookups once (each ~1 µs)."""
        ids = self._ballids
        if ids is None:
            m = self.m
            j = m.joint("ball")
            ids = self._ballids = (int(j.qposadr[0]), int(j.dofadr[0]), m.body("ball").id, m.body("plate").id)
        return ids

    def ball_axes(self) -> np.ndarray:
        """The ball's own axes in the world, its columns."""
        return self.view().xmat[self._ball_ids()[2]].reshape(3, 3).copy()

    def ball_state(self) -> dict:
        """Ball on the plate, in the plate frame: position (mm; z = gap from the
        top surface to the ball's bottom), velocity (mm/s) and spin (rad/s),
        both relative to the plate; plus world position and velocity. (One view, its rows by
        address, the cross product written out as numpy's: the same bits as by name and np.cross.)"""
        qa, da, bb, pb = self._ball_ids()
        if (ball := self.ball) is None:
            raise ValueError("this plant has no ball")  # unreachable: _ball_ids raised
        rd = self.view()  # its own arrays untouched
        R, x = rd.xmat[pb].reshape(3, 3).copy(), rd.xpos[pb].copy()  # plate_frame()
        p = rd.qpos[qa : qa + 3]  # d's, or carried to now within a macro (plant/macro.py)
        v = rd.qvel[da : da + 3]
        local = R.T @ (p - x) / MM
        local[2] -= self.plate_top + ball.radius / MM
        # the plate's motion at its frame origin xpos (XBODY; BODY is at the center of mass)
        vp = np.zeros(6)
        mujoco.mj_objectVelocity(self.m, rd, mujoco.mjtObj.mjOBJ_XBODY, pb, vp, 0)
        (a0, a1, a2), (b0, b1, b2) = vp[:3].tolist(), (p - x).tolist()
        w_plate, v_plate = vp[:3], vp[3:] + np.array([a1 * b2 - a2 * b1, a2 * b0 - a0 * b2, a0 * b1 - a1 * b0])
        # a free joint's angular velocity is in the ball's own (rotating) frame
        w_ball = rd.xmat[bb].reshape(3, 3) @ rd.qvel[da + 3 : da + 6]
        return {
            "pos": local,
            "vel": R.T @ (v - v_plate) / MM,
            "spin": R.T @ (w_ball - w_plate),
            "world": p / MM,
            "world_vel": v / MM,
        }
