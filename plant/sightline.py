"""The ball's line of sight: is it seen, or hidden by the machine (mounts, legs)? The MuJoCo half of the camera: the pinhole model
(hw/camera.py) says where the ball is, this says whether the simulated machine lets the light through."""

from __future__ import annotations

import mujoco
import numpy as np

from core.units import MM
from hw.camera import Camera, unit
from plant.visual import Visual


class Sightline:
    """Is the ball's center seen, or hidden by the machine (mounts, legs)?

    A ray from just past the lens to the ball's center, against every
    geom of the MuJoCo model; see-through geoms (alpha < 1: the cover, the
    plate) are passed through. Refraction moves the ray < 1 mm: ignored.
    """

    START_MM = 2.0  # past the stand-in's lens barrel rim

    def __init__(self, m: mujoco.MjModel, cam: Camera, visual: Visual | None = None):
        """visual: the visual meshes' own model (plant/visual.py Visual), when m was built without them."""
        self.m, self.cam, self.visual = m, cam, visual
        self.ball = m.geom("ball").id
        self.clear = m.geom_rgba[:, 3] < 1
        self.gid, self.vgid = np.zeros(1, np.int32), np.zeros(1, np.int32)
        self.groups = np.array([1, 1, 1, 0, 1, 1], np.uint8)  # not group 3: contact geoms (the plate's
        # collider, twin/proxies.py's proxies) stand in for parts the visual meshes already are

    def visible(self, d: mujoco.MjData, center_mm: np.ndarray) -> bool:
        """d's kinematics current (plant/plant.py `view`). The nearest geom of both models, as one."""
        u = unit(center_mm - self.cam.eye)
        p = (self.cam.eye + self.START_MM * u) * MM
        vis = self.visual
        vv = (vis.at(d), vis.clear) if vis is not None else None  # (model, data), see-through
        while True:
            dist = mujoco.mj_ray(self.m, d, p, u, self.groups, True, -1, self.gid)
            g = int(self.gid[0])
            if vv is not None:
                (vm, vd), vclear = vv
                vdist = mujoco.mj_ray(vm, vd, p, u, self.groups, True, -1, self.vgid)
                if (v := int(self.vgid[0])) >= 0 and (g < 0 or vdist < dist):
                    if not vclear[v]:
                        return False
                    p = p + (vdist + 1e-6) * u
                    continue
            if g < 0 or g == self.ball:
                return True  # nothing in the way (or the ball itself)
            if not self.clear[g]:
                return False
            p = p + (dist + 1e-6) * u  # through the see-through slab face
