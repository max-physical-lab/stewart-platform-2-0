"""The camera on the simulated machine: frames of the ball, late and noisy.

Each frame (global shutter, `fps`) is exposed at once; its result reaches the
host `latency` s after the exposure (USB transfer + detection; ASSUMED
until measured: time a LED flash against the host clock). The plant renders
the frame truthfully: the ball's center through the real plate pose and
both acrylic slabs (hw/camera.py), plus pixel noise. The frame carries
the pixel; reading it back onto the plate is the host's (host/session/modes.py
Balance, with its belief of the plate pose: host/session/host.py), which fills `xy`.
A ball outside the image or hidden by the machine, or not yet placed
(parked), gives a frame without a pixel.

Units: mm, s, plate frame (plant/plant.py ball_state's `pos`).
"""

from __future__ import annotations

import math
import os
from collections import deque
from dataclasses import replace

import numpy as np

from hw.camera import Camera, CameraSpec, Frame, camera_fps
from plant.sightline import Sightline
from plant.plant import Plant


def _spec(plant: Plant, spec: CameraSpec | None) -> CameraSpec:
    """The sensor's spec: the default takes the frame rate of the plant's own rig, an explicit spec is the caller's."""
    return CameraSpec(fps=camera_fps(plant.rig)) if spec is None else spec


class Sensor:
    def __init__(self, plant: Plant, spec: CameraSpec | None = None, seed: int = 0, phase: float = 0.0):
        """`phase`: s after now of the first exposure. `spec` None: the default CameraSpec."""
        self.plant, self.spec = plant, _spec(plant, spec)
        self.cam = Camera(plant.rig)
        self.sight = Sightline(plant.m, self.cam)
        self.rng = np.random.default_rng(seed)
        self.rng_d = np.random.default_rng([seed, 1])  # the diameter's own: the pixels' stream as before it
        self.next = plant.t + phase  # first exposure, s
        self.queue: deque[Frame] = deque()

    @classmethod
    def drawn(cls, plant: Plant, rng, spec: CameraSpec | None = None) -> Sensor:
        """The camera free-running on its own clock, as on the machine: its noise seed and
        its first exposure (within a frame of now) drawn from `rng` (the session's)."""
        spec = _spec(plant, spec)
        return cls(plant, spec, int(rng.integers(2**63)), float(rng.uniform(0, 1 / spec.fps)))

    def _expose(self, t: float) -> Frame:
        p = self.plant
        s = p.ball_state()
        ready = t + self.spec.latency
        if not p.placed or p.ball is None:  # parked: nothing to project
            return Frame(t, ready, None, s["pos"][:2].copy())
        R, _ = p.plate_frame()
        center = s["world"]
        px = self.cam.project(center, R)
        if not (self.cam.in_image(px) and self.sight.visible(p.view(), center)):
            return Frame(t, ready, None, s["pos"][:2].copy())
        ball = p.ball
        assert ball is not None  # placed
        d_px = self.cam.diameter(center, R, ball.radius_mm, px) + self.rng_d.normal(0, self.spec.noise_d_px)
        off = 0.0
        if os.environ.get("LAB_JUMP"):  # LAB
            from lab.jump import aside

            off = aside(s["pos"], self.rng)
        return Frame(t, ready, px + off + self.rng.normal(0, self.spec.noise_px, 2), s["pos"][:2].copy(), d_px=d_px)

    def idle_until(self) -> tuple[float, float]:
        """(t, ready): update has nothing to do on a step that ends before t and before
        ready − 1e-12 (an exposure due, a frame in)."""
        return self.next - 1e-12, self.queue[0].ready if self.queue else math.inf

    def update(self) -> list[Frame]:
        """Call after each plant step: expose if due; frames now at the host."""
        t = self.plant.t
        if t >= self.next - 1e-12:
            self.queue.append(self._expose(t))
            # one exposure a period: those of a stretch nobody stepped the camera through (a boot) are not made up, the phase is kept
            self.next += (1 + max(0, int((t - self.next) * self.spec.fps))) / self.spec.fps
        out = []
        while self.queue and self.queue[0].ready <= t + 1e-12:
            f = self.queue.popleft()
            out.append(replace(f, t=f.t + self.spec.stamp) if self.spec.stamp else f)
        return out
