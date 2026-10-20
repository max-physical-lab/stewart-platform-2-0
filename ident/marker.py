"""A camera frame of markers fixed on the plate (the camera under the cover sees the plate's top through it).

On the real machine a printed pattern on the plate; here the plant's camera model (balance/camera.py) projects points
at fixed plate-frame positions through the true plate pose, with the ball camera's pixel noise and latency
(balance/sensor.py CameraSpec). The frame carries the pixels of every marker (`marks`, k × 2). The marker is what
a calibration needs that a ball cannot give: the plate's pose from the camera alone (ident/latency.py,
ident/camera.py), with no ball dynamics in between.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from balance.kin import ZERO
from balance.sensor import Frame, Sensor

MM = 1e-3
MARKS = np.array([[60.0, 40.0], [-60.0, 40.0], [-60.0, -40.0], [60.0, -40.0], [0.0, 0.0]])  # plate-frame mm (x, y)


@dataclass(frozen=True)
class MarkFrame(Frame):
    marks: np.ndarray | None = None  # (k, 2) pixels, noisy


class MarkerSensor(Sensor):
    def __init__(self, plant, marks=MARKS, spec=None, seed: int = 0, phase: float = 0.0, cam=None):
        super().__init__(plant, spec, seed, phase)
        self.local = np.column_stack([np.asarray(marks, float), np.full(len(marks), self.cam.plate_top)])
        if cam is not None:  # a camera other than the rig's (the hidden intrinsics of a test)
            self.cam = cam

    def _expose(self, t: float) -> Frame:
        p = self.plant
        R, x = p.plate_frame()
        pts = x / MM + (R @ self.local.T).T  # world mm
        px = np.array([self.cam.project(q, R) for q in pts])
        ready = t + self.spec.latency
        if not all(self.cam.in_image(u) for u in px):
            return MarkFrame(t, ready, None, np.zeros(2))
        noisy = px + self.rng.normal(0, self.spec.noise_px, px.shape)
        return MarkFrame(t, ready, noisy[0], np.zeros(2), marks=noisy)


def pixels(pose, cam, local=None) -> np.ndarray:
    """Where the markers show for a plate at `pose` (mm, deg; the camera's frame): the model the estimators fit."""
    from balance.kin import pose_rotation
    R = pose_rotation(*pose[3:])
    local = np.column_stack([MARKS, np.full(len(MARKS), cam.plate_top)]) if local is None else local
    return np.array([cam.project(cam.center + pose[:3] + R @ q, R) for q in local])


_ = ZERO
