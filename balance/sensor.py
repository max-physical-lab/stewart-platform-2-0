"""What the host learns of the ball: camera frames, late and noisy.

Each frame (global shutter, `fps`) is exposed at once; its result reaches the
host `latency` s after the exposure (USB transfer + detection; ASSUMED
until measured: time a LED flash against the host clock). The plant renders
the frame truthfully: the ball's center through the real plate pose and
both acrylic slabs (balance/camera.py), plus pixel noise. The host then
interprets the pixel with what it believes the plate pose was: its own
command (`pose="command"`: the platform lags it, and a mis-leveled home,
Plant.offset, is invisible), or the true pose (`"true"`, an upper bound:
encoders + FK at the frame time). A ball outside the image or hidden by
the machine gives a frame without a position.

Units: mm, s, plate frame (balance/plant.py ball_state's `pos`).
"""

from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np

from .camera import Camera, Sightline
from .kin import pose_rotation
from .plant import Plant


@dataclass(frozen=True)
class CameraSpec:
    fps: float = 120.0  # DECXIN-2633V2 at 1280×960
    latency: float = 0.020  # s, exposure -> result at the host (ASSUMED)
    noise_px: float = 0.3  # ball-center noise, px rms per axis (ASSUMED: a fitted outline)
    pose: str = "command"  # what the host takes the plate pose to be


@dataclass(frozen=True)
class Frame:
    t: float  # exposure time, s
    ready: float  # when the host has it
    xy: np.ndarray | None  # ball center, plate frame, mm (None: not seen)
    px: np.ndarray | None  # its pixel
    truth: np.ndarray  # where the ball really was (plate frame, mm): for logs, not for the host


class Sensor:
    def __init__(self, plant: Plant, spec: CameraSpec = CameraSpec(), seed: int = 0, phase: float = 0.0):
        if spec.pose not in ("command", "true"):
            raise ValueError(f"pose {spec.pose!r}: 'command' or 'true'")
        self.plant, self.spec = plant, spec
        rig = {"camera": plant.rig["camera"], "platform": plant.rig["platform"]}
        self.cam = Camera(rig)
        self.sight = Sightline(plant.m, self.cam)
        self.rng = np.random.default_rng(seed)
        self.next = phase  # first exposure, s
        self.queue: deque[Frame] = deque()
        self.frames: list[Frame] = []  # every frame delivered (logs)

    def _belief(self) -> tuple[np.ndarray, np.ndarray]:
        """Plate (R, origin mm) as the host believes it at this exposure."""
        if self.spec.pose == "true":
            R, x = self.plant.plate_frame()
            return R, x * 1e3
        pose = self.plant.target
        return pose_rotation(*pose[3:]), self.cam.center + pose[:3]

    def _expose(self, t: float) -> Frame:
        p = self.plant
        s = p.ball_state()
        R, x = p.plate_frame()
        center = s["world"]
        px = self.cam.project(center, R)
        ready = t + self.spec.latency
        if not (self.cam.in_image(px) and self.sight.visible(p.d, center)):
            return Frame(t, ready, None, None, s["pos"][:2].copy())
        px = px + self.rng.normal(0, self.spec.noise_px, 2)
        Rb, xb = self._belief()
        xy = self.cam.backproject(px, Rb, xb, p.ball.radius * 1e3)[:2]
        return Frame(t, ready, xy, px, s["pos"][:2].copy())

    def update(self) -> list[Frame]:
        """Call after each plant step: expose if due; frames now at the host."""
        t = self.plant.t
        if t >= self.next - 1e-12:
            self.queue.append(self._expose(t))
            self.next += 1 / self.spec.fps
        out = []
        while self.queue and self.queue[0].ready <= t + 1e-12:
            out.append(self.queue.popleft())
        self.frames += out
        return out
