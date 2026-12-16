"""The plate's pose and the ball's place in the plate frame for the response's sampler: a pose and an xy, not
`ball_state()`'s velocities (~160 µs a call, measured). Reads go through `Plant.view()` (plant/reads.py), which
leaves the plant's own arrays alone. view() caches a scratch MjData on the plant: call `read()` from the session
thread only (the plant's owner), never from a page or another thread.
"""

from __future__ import annotations

import numpy as np

from kin.crank import pose_of
from core.units import MM


class Readout:
    def __init__(self, plant):
        self.plant = plant
        self.ball = plant.m.joint("ball").qposadr[0] if plant.m.njnt and plant.ball else None

    def read(self) -> tuple[np.ndarray, np.ndarray | None]:
        """(pose [mm, deg], the ball's xy in the plate frame [mm] — None: no ball on the plate) now."""
        p = self.plant
        rd = p.view()
        b = rd.body("plate")
        R, x = b.xmat.reshape(3, 3), b.xpos
        pose = pose_of(R, x / MM - p.center)
        if not p.placed or self.ball is None:
            return pose, None
        return pose, (R.T @ (rd.qpos[self.ball : self.ball + 3] - x) / MM)[:2]


def ball_block(p) -> dict | None:
    """The ball as a frame says it (world mm, its orientation, its velocity mm/s): None while none is on the machine (the frame's `sim.ball`,
    the emulator's EMU_WORLD: host/emu/worldwire.py)."""
    if not p.placed:
        return None
    jt = p.m.joint("ball")
    j, v = jt.qposadr[0], jt.dofadr[0]
    return {
        "pos": (p.d.qpos[j : j + 3] * 1e3).tolist(),
        "quat": p.d.qpos[j + 3 : j + 7].tolist(),
        "vel": (p.d.qvel[v : v + 3] * 1e3).tolist(),
    }
