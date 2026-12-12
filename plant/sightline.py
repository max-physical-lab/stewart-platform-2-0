"""The ball's line of sight: is it seen, or hidden by the machine (mounts, legs)? The MuJoCo half of the camera: the pinhole model
(hw/camera.py) says where the ball is, this says whether the simulated machine lets the light through.

The ray is cast against the physics model's own geoms, the contact proxies (twin/proxies.py: a convex cover of every part) and the
legs' primitives, not against the CAD's visual meshes: a model of those alone was +229 MB of each hub (#790). Against that model,
12-13, 36,000 rays at 40 poses: the proxies never showed a ball the meshes hid, and hid 0.2 % of the rays the meshes let through
(tests/test_visual.py)."""

from __future__ import annotations

import mujoco
import numpy as np

from core.units import MM
from hw.camera import Camera, unit

SEE_THROUGH = ("plate", "plate.legs", "px_cover")  # the moving plate (the ball's disk, the legs' disk) and the cover


class Sightline:
    """Is the ball's center seen, or hidden by the machine (mounts, legs)?

    A ray from just past the lens to the ball's center, against every
    geom of the MuJoCo model; SEE_THROUGH and the geoms of alpha 0 (the
    table) are passed through (the proxies' other alphas are their debug
    colour). Refraction moves the ray < 1 mm: ignored.
    """

    START_MM = 2.0  # past the stand-in's lens barrel rim

    def __init__(self, m: mujoco.MjModel, cam: Camera):
        self.m, self.cam = m, cam
        self.ball = m.geom("ball").id
        self.clear = m.geom_rgba[:, 3] == 0
        for name in SEE_THROUGH:
            self.clear[m.geom(name).id] = True
        self.gid = np.zeros(1, np.int32)

    def visible(self, d: mujoco.MjData, center_mm: np.ndarray) -> bool:
        """d's kinematics current (plant/plant.py `view`)."""
        u = unit(center_mm - self.cam.eye)
        p = (self.cam.eye + self.START_MM * u) * MM
        while True:
            dist = mujoco.mj_ray(self.m, d, p, u, None, True, -1, self.gid)
            g = int(self.gid[0])
            if g < 0 or g == self.ball:
                return True  # nothing in the way (or the ball itself)
            if not self.clear[g]:
                return False
            p = p + (dist + 1e-6) * u  # through the see-through slab face
