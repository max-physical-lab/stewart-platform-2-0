"""The plate's pose and the ball's place in the plate frame, read without touching the plant.

`Plant.pose()`/`ball_state()` sync the plant's own MjData first (mj_kinematics, comPos, comVel: ~65 µs and
~160 µs a call, measured): it writes d.xmat/xpos, which the next step's plate-frame loads read
(balance/external.py `total`), so WHEN a read happens changes the trajectory (~1e-11, measured), and the
response's sampler at 400 Hz was the costliest thing a disturbance asked of the session thread. Here
the same numbers come from a scratch MjData: qpos copied, mj_kinematics only (nothing else is needed for a
pose), the plant's arrays untouched, bit-equal to what a synced plant reads (tests/test_host_disturb.py).
"""

from __future__ import annotations

import mujoco
import numpy as np

from balance.kin import pose_of

MM = 1e-3


class Readout:
    def __init__(self, plant):
        self.plant = plant
        self.rd = mujoco.MjData(plant.m)
        self.plate = plant.m.body("plate").id
        self.ball = plant.m.joint("ball").qposadr[0] if _has(plant.m, "ball") else None

    def read(self) -> tuple[np.ndarray, np.ndarray | None]:
        """(pose [mm, deg], the ball's xy in the plate frame [mm] — None: no ball on the plate) now."""
        p, rd = self.plant, self.rd
        rd.qpos[:] = p.d.qpos
        mujoco.mj_kinematics(p.m, rd)
        R, x = rd.xmat[self.plate].reshape(3, 3), rd.xpos[self.plate]
        pose = pose_of(R, x / MM - p.center)
        if not p.placed or self.ball is None:
            return pose, None
        return pose, (R.T @ (p.d.qpos[self.ball:self.ball + 3] - x) / MM)[:2]


def _has(m, name: str) -> bool:
    return mujoco.mj_name2id(m, mujoco.mjtObj.mjOBJ_JOINT, name) >= 0
