"""The camera on the simulated machine: frames of the ball, late and noisy.

Each frame (global shutter, `fps`) is exposed at once; its result reaches the
host `latency` s after the exposure (USB transfer + detection), or with a `wire` at
the end of the transfer under way, and its time is then what the host makes of its
arrival, as on the machine (hw/beat.py). The plant renders
the frame truthfully: the ball's center through the real plate pose and
both acrylic slabs (hw/camera.py), plus pixel noise and, for a ball that is not alike all round
(hw/ball.py `sight`), an error that turns with it. The frame carries
the pixel; reading it back onto the plate is the host's (host/session/modes.py
Balance, with its belief of the plate pose: host/session/host.py), which fills `xy`.
A ball outside the image or hidden by the machine, or not yet placed
(parked), gives a frame without a pixel.

Units: mm, s, plate frame (plant/plant.py ball_state's `pos`).
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import replace

import numpy as np

from hw.ball import Ball
from hw.beat import Beat
from hw.camera import Camera, CameraSpec, Frame, ball_stream, camera_fps
from plant.sightline import Sightline
from plant.plant import Plant
from plant.rolling import surface


class Sensor:
    def __init__(self, plant: Plant, spec: CameraSpec | None = None, seed: int = 0, phase: float = 0.0):
        """`phase`: s after now of the first exposure. `spec` None: `nominal`, at the frame rate of the plant's own rig."""
        self.plant, self.spec = plant, self._spec(plant, spec)
        self.cam = Camera(plant.rig)
        self.sight = Sightline(plant.m, self.cam)
        self.rng = np.random.default_rng(seed)
        self.rng_d = np.random.default_rng([seed, 1])  # the diameter's own: the pixels' stream as before it
        self.next = plant.t + phase  # first exposure, s
        self.queue: deque[Frame] = deque()
        self.beat = Beat(self.spec.fps)
        self._seen_of: tuple[Ball, np.ndarray] | None = None  # the ball and its `sight` over its surface

    @classmethod
    def _spec(cls, plant: Plant, spec: CameraSpec | None) -> CameraSpec:
        return cls.nominal(camera_fps(plant.rig)) if spec is None else spec

    @staticmethod
    def nominal(fps: float) -> CameraSpec:
        return ball_stream(fps)

    @classmethod
    def drawn(cls, plant: Plant, rng, spec: CameraSpec | None = None) -> Sensor:
        """The camera free-running on its own clock, as on the machine: its noise seed and
        its first exposure (within a frame of now) drawn from `rng` (the session's)."""
        spec = cls._spec(plant, spec)
        return cls(plant, spec, int(rng.integers(2**63)), float(rng.uniform(0, 1 / spec.fps)))

    def _expose(self, t: float) -> Frame:
        p = self.plant
        s = p.ball_state()
        ready, t = self._told(t)
        if not p.placed or p.ball is None:  # parked: nothing to project
            return Frame(t, ready, None, s["pos"][:2].copy())
        R, _ = p.plate_frame()
        center = s["world"]
        px = self.cam.project(center + self._astray(p.ball, R[:, 2]), R)
        if not (self.cam.in_image(px) and self.sight.visible(p.view(), center)):
            return Frame(t, ready, None, s["pos"][:2].copy())
        ball = p.ball
        assert ball is not None  # placed
        d_px = self.cam.diameter(center, R, ball.radius_mm, px) + self.rng_d.normal(0, self.spec.noise_d_px)
        return Frame(t, ready, px + self.rng.normal(0, self.spec.noise_px, 2), s["pos"][:2].copy(), d_px=d_px)

    def _astray(self, ball: Ball, up: np.ndarray) -> np.ndarray:
        """How far off its middle the ball is taken to be (world, mm), by the side it turns `up` to the camera: the slope of a height over its surface."""
        if not ball.sight:
            return np.zeros(3)
        if self._seen_of is None or self._seen_of[0] is not ball:
            rng = np.random.default_rng([int(ball.relief_seed), 3])
            self._seen_of = ball, surface(ball.sight * 1e3, ball.sight_len, rng)
        waves, axes = self._seen_of[1], self.plant.ball_axes()
        k = waves[:, :3]
        off = axes @ (waves[:, 4] * np.sin(k @ (ball.radius * up @ axes) + waves[:, 3]) @ k)
        return off - (off @ up) * up

    def _told(self, t: float) -> tuple[float, float]:
        """(when the frame exposed at `t` is at the host, the exposure the host makes of that)."""
        late, wire = self.spec.latency, self.spec.wire
        if not wire:
            return t + late, t
        ready = math.ceil((t + late - wire / 2) / wire) * wire
        return ready, self.beat(ready) - late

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
