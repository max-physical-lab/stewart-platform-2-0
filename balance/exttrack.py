"""The external cameras on the simulated machine: views of the ball, each late, noisy and on its own clock.

`ExtTracker` is a sensor beside balance/sensor.py's (same `update` / `idle_until`, so host/runner.py takes
either, or both through `Sensors`): every camera exposes at its own instants (phase drawn within a frame,
clock rate off by N(0, skew_ppm)), the whole image at once (global shutter). A view is the ball's true center
at the exposure instant (the plant's state at the step carried back to it along its velocity: never `p.d`, but
`ball_state()`) through the true camera, plus N(0, noise_px) per axis; it reaches the host `latency` s after the
exposure (`ready`), and `update` hands out nothing before that. The ball is unseen when the camera does not
see it (balance/extcam.py: out of the image, too small, hidden by the machine at the plate's real pose or by
another camera), or the ball is parked. The host reads a view as a RAY from its belief of the camera's pose
(`belief` rig; the truth may differ: ExtRig.perturbed) with the angular σ it assumes (spec.sigma).

A `View` is what reaches host/host.py `frame`: `external = True` sends it to the mode's `ext`, not `frame`.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field

import numpy as np

from .extcam import ExtRig, ExtSpec, preset

MM = 1e-3


@dataclass(frozen=True)
class View:
    t: float  # exposure instant, s
    ready: float  # when the host has it
    cam: int
    px: np.ndarray | None  # the ball's center, pixels (None: not seen)
    origin: np.ndarray | None = None  # the camera's position, mm world, as the host believes it
    direction: np.ndarray | None = None  # the pixel's unit ray, world, as the host believes the camera
    sigma: float = 0.0  # rad per axis the host assumes
    truth: np.ndarray | None = field(default=None, repr=False)  # the ball's true center then: for logs, not the host
    external = True


class PlantSource:
    """What the tracker reads of a balance/plant.py Plant: time, the ball (world mm, mm/s), the plate's pose."""

    def __init__(self, plant):
        self.p = plant

    @property
    def t(self) -> float:
        return self.p.t

    @property
    def placed(self) -> bool:
        return self.p.placed

    def ball(self) -> tuple[np.ndarray, np.ndarray]:
        s = self.p.ball_state()  # (view(): the instant's, within a macro too)
        return s["world"], s["world_vel"]

    def plate(self) -> tuple[np.ndarray, np.ndarray]:
        R, x = self.p.plate_frame()
        return R, x / MM

    @property
    def radius(self) -> float:
        return self.p.ball.radius / MM


class ExtTracker:
    def __init__(self, src, rig: ExtRig, belief: ExtRig | None = None, seed: int = 0, phase=None):
        """src: PlantSource or alike (t, placed, ball(), plate(), radius). `phase`: s after now of each camera's first
        exposure (None: drawn within a frame). `belief`: the rig as calibrated (None: the truth)."""
        self.src, self.rig, self.belief = src, rig, rig if belief is None else belief
        self.spec: ExtSpec = rig.cams[0].spec
        rng = np.random.default_rng([seed, 5])
        self.rng = np.random.default_rng([seed, 6])
        n = rig.n
        self.period = (1 / self.spec.fps) / (1 + rng.normal(0, self.spec.skew_ppm * 1e-6, n))  # each its own clock
        ph = rng.uniform(0, 1 / self.spec.fps, n) if phase is None else np.broadcast_to(np.asarray(phase, float), n)
        self.next = src.t + ph
        self.queue: deque[View] = deque()

    def _expose(self, k: int, te: float) -> View:
        s, cam = self.src, self.rig.cams[k]
        ready = te + self.spec.latency
        if not s.placed:
            return View(te, ready, k, None)
        p, v = s.ball()
        p = p - v * (s.t - te)  # the exposure instant, not the step's
        R, x = s.plate()
        if not self.rig.seen(p, s.radius, R, x)[k]:
            return View(te, ready, k, None, truth=p.copy())
        uv = cam.project(p)[0] + self.rng.normal(0, self.spec.noise_px, 2)
        b = self.belief.cams[k]
        return View(te, ready, k, uv, b.pos, b.ray(uv), self.spec.sigma, p.copy())

    def idle_until(self) -> tuple[float, float]:
        """(t, ready): update has nothing to do on a step that ends before t and before ready − 1e-12."""
        return float(self.next.min()) - 1e-12, self.queue[0].ready if self.queue else math.inf

    def update(self) -> list[View]:
        """Call after each plant step: expose what is due (in time order); the views now at the host."""
        t = self.src.t
        while (k := int(self.next.argmin())) >= 0 and self.next[k] <= t + 1e-12:
            self.queue.append(self._expose(k, float(self.next[k])))
            self.next[k] += self.period[k]
        out = []
        while self.queue and self.queue[0].ready <= t + 1e-12:
            out.append(self.queue.popleft())
        return out


class Sensors:
    """The under-plate camera and the external tracker on one runner: both `update`d, frames in the order they reach the host."""

    def __init__(self, sensor, tracker: ExtTracker):
        self.sensor, self.tracker, self.cam = sensor, tracker, sensor.cam

    def idle_until(self) -> tuple[float, float]:
        (a, b), (c, d) = self.sensor.idle_until(), self.tracker.idle_until()
        return min(a, c), min(b, d)

    def update(self) -> list:
        out = self.sensor.update() + self.tracker.update()
        out.sort(key=lambda f: f.ready)
        return out


@dataclass(frozen=True)
class ExtOpt:
    """The trial builders' `ext=` option (catching/stroke.py `sensed`)."""

    rig: str | ExtRig = "ext3"  # a preset (balance/extcam.py PRESETS, the default layout) or a rig in world mm
    only: bool = False  # the flight filter takes the external views alone (the under-plate camera still balances)
    miscal: tuple = (0.0, 0.0)  # (mm, deg): the true cameras off their calibration by N(0, ·) per axis

    def build(self, plant, camera, seed: int = 0) -> ExtTracker:
        """The tracker on `plant` (camera: its balance/camera.py Camera, for the anchor: the plate top's center at home)."""
        anchor = np.asarray(camera.center, float) + [0, 0, float(plant.home[2]) + camera.plate_top]
        belief = preset(self.rig, anchor) if isinstance(self.rig, str) else self.rig
        truth = belief if not any(self.miscal) else belief.perturbed(np.random.default_rng([seed, 7]), *self.miscal)
        return ExtTracker(PlantSource(plant), truth, belief, seed)
