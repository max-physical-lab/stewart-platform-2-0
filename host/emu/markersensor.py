"""The simulated marker camera: host/sense/marker.py's MarkFrames from the plant's own camera model, with its pixel noise and latency.

The plant's camera (plant/sensor.py CameraSpec) projects the board's corners through the true plate pose; the reading it returns is
host/sense/marker.py's MarkFrame, the same one the real board gives. Only the source is simulated, so this module lives on the sim side
(it needs the plant); the real path never imports it.
"""

from __future__ import annotations

import numpy as np

from core.units import MM
from hw.camera import CameraSpec, Frame
from host.sense.marker import MARKS, USABLE, MarkFrame, local_of, observe
from plant.sensor import Sensor


class MarkerSensor(Sensor):
    def __init__(self, plant, marks=MARKS, spec=None, seed: int = 0, phase: float = 0.0, cam=None, usable=None):
        super().__init__(plant, spec, seed, phase)
        self.local = local_of(self.cam, marks)
        self.usable = (
            (USABLE if marks is MARKS else np.ones(len(marks), bool)) if usable is None else usable
        )  # the printed corners: the board's own marks only
        if cam is not None:  # a camera other than the rig's (the hidden intrinsics of a test)
            self.cam = cam

    @staticmethod
    def nominal(fps: float) -> CameraSpec:
        return CameraSpec(
            fps
        )  # (the marks' stream is another camera mode: the ball's lag and noise say nothing of it, #1056)

    def _expose(self, t: float) -> Frame:
        p = self.plant
        R, x = p.plate_frame()
        pts = x / MM + (R @ self.local.T).T  # world mm
        px = np.full(
            (len(pts), 2), np.nan
        )  # the unprinted corners are never projected (a plate board prints half of its corners)
        for i in np.flatnonzero(self.usable):
            px[i] = self.cam.project(pts[i], R)
        ready = t + self.spec.latency
        ids, seen = observe(px, self.cam, self.spec.noise_px, self.rng, self.usable)
        if not len(ids):
            return MarkFrame(t, ready, None, np.zeros(2), ids=ids, marks=None)
        return MarkFrame(t, ready, seen[0], np.zeros(2), marks=seen, ids=ids)
