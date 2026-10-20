"""The external cameras on the simulated machine: views of the ball, each late, noisy and on its own clock.

`ExtTracker` is a sensor beside balance/sensor.py's (same `update` / `idle_until`, so host/runner.py takes
either, or both through `Sensors`): every camera exposes at its own instants (phase drawn within a frame,
clock rate off by N(0, skew_ppm)), the whole image at once (global shutter). A view is the ball's true center
at the exposure instant (the plant's state at the step carried back to it along its velocity: never `p.d`, but
`ball_state()`) through the true camera, plus N(0, noise_px) per axis; it reaches the host `latency` s after the
exposure (`ready`), and `update` hands out nothing before that. The ball is unseen when the camera does not
see it (balance/extcam.py: out of the image, too small, hidden by the plate, a mount or another camera, or smeared:
below), or the ball is parked.

Cameras on the plate (the default): the camera's world pose is the plate's TRUE pose at the exposure instant (the step's,
carried back along the plate's velocities) x its mount; during the exposure (`spec.exposure`) the ball moves across the
image by the angular rate of its bearing, ball and camera velocities and the plate's rotation together, so the blur is
f*|rate|*exposure px: the centroid sigma grows by blur_k per px of blur, a blur over two ball diameters is not detected.
The HOST has only the mount and its belief of the plate's pose: a view is a ray in the mount's frame (`origin`,
`direction`) with the time `pose_t` = exposure + N(0, sync) at which it reads the plate (host/host.py `belief`: FK
or the command, plus whatever hidden level error and tracking error the truth has and the belief has not: they rotate
the ray). Fixed cameras: the ray is in the world.

A `View` is what reaches host/host.py `frame`: `external = True` sends it to the mode's `ext`, not `frame`.
"""

from __future__ import annotations

import math
from collections import deque
from dataclasses import dataclass, field

import numpy as np

from .extcam import ExtRig, ExtSpec, preset, ring, spec_of

MM = 1e-3


@dataclass(frozen=True)
class View:
    t: float  # exposure instant, s
    ready: float  # when the host has it
    cam: int
    px: np.ndarray | None  # the ball's center, pixels (None: not seen)
    origin: np.ndarray | None = None  # the camera's position in the mount's frame, mm, as calibrated
    direction: np.ndarray | None = None  # the pixel's unit ray, same frame
    sigma: float = 0.0  # rad per axis the host assumes (blur included)
    mounted: bool = True  # the frame is the plate's (read the plate at pose_t), else the world's
    pose_t: float = 0.0  # when the host reads the plate: exposure + sync error
    truth: np.ndarray | None = field(default=None, repr=False)  # the ball's true center then: for logs, not the host
    blur: float = 0.0  # px, for logs
    external = True


def rotate(w: np.ndarray, R: np.ndarray, dt: float) -> np.ndarray:
    """R turned by the angular velocity w (world, rad/s) for dt s (Rodrigues)."""
    a = np.linalg.norm(w) * dt
    if abs(a) < 1e-12:
        return R
    k = w / np.linalg.norm(w)
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return (np.eye(3) + math.sin(a) * K + (1 - math.cos(a)) * K @ K) @ R


class PlantSource:
    """What the tracker reads of a balance/plant.py Plant: time, the ball (world mm, mm/s), the plate's pose and velocity."""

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

    def plate_vel(self) -> tuple[np.ndarray, np.ndarray]:
        """(linear mm/s of the plate's origin, angular rad/s), world."""
        import mujoco  # noqa: PLC0415 (a plant is in hand: it is loaded)

        p = self.p
        vp = np.zeros(6)
        mujoco.mj_objectVelocity(p.m, p.view(), mujoco.mjtObj.mjOBJ_XBODY, p.m.body("plate").id, vp, 0)  # pyright: ignore[reportAttributeAccessIssue]
        return vp[3:] / MM, vp[:3].copy()

    @property
    def radius(self) -> float:
        return self.p.ball.radius / MM


class ExtTracker:
    def __init__(self, src, rig: ExtRig, belief: ExtRig | None = None, seed: int = 0, phase=None):
        """src: PlantSource or alike (t, placed, ball(), plate(), plate_vel(), radius). `phase`: s after now of each camera's first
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

    def _blur(self, cam, p, v, x, vl, w) -> float:
        """px the ball smears across the image during the exposure: camera at world pose `cam` on a plate at x moving
        vl and turning w (zeros: a fixed camera)."""
        u = p - cam.pos
        dist = float(np.linalg.norm(u))
        uh = u / dist
        rel = v - (vl + np.cross(w, cam.pos - x))
        rate = (rel - (rel @ uh) * uh) / dist - np.cross(w, uh)
        return self.spec.f * float(np.linalg.norm(rate)) * self.spec.exposure

    def _expose(self, k: int, te: float) -> View:
        s, spec, rig = self.src, self.spec, self.rig
        ready = te + spec.latency
        if not s.placed:
            return View(te, ready, k, None, mounted=rig.mounted)
        p, v = s.ball()
        dt = s.t - te
        p = p - v * dt  # the exposure instant, not the step's
        R, x = s.plate()
        vl, w = s.plate_vel() if rig.mounted else (np.zeros(3), np.zeros(3))
        if rig.mounted:
            R, x = rotate(w, R, -dt), x - vl * dt  # (the plate's pose then)
        miss = View(te, ready, k, None, truth=p.copy(), mounted=rig.mounted)
        if not rig.seen(p, s.radius, R, x)[k]:
            return miss
        cam = rig.cams[k]
        q = (p - x) @ R if rig.mounted else p  # the ball in the mount's frame
        blur = self._blur(cam.world(R, x) if rig.mounted else cam, p, v, x, vl, w)
        if blur > 2 * float(cam.diameter(q, s.radius)):
            return miss
        uv = cam.project(q)[0] + self.rng.normal(0, math.hypot(spec.noise_px, spec.blur_k * blur), 2)
        b = self.belief.cams[k]
        pose_t = te + self.rng.normal(0, spec.sync) if rig.mounted else te
        return View(te, ready, k, uv, b.pos, b.ray(uv), math.hypot(spec.sigma, spec.blur_k * blur / spec.f), rig.mounted,
                    pose_t, p.copy(), blur)

    def idle_until(self) -> tuple[float, float]:
        """(t, ready): update has nothing to do on a step that ends before t and before ready - 1e-12."""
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

    rig: str | ExtRig = "ext3"  # a preset (balance/extcam.py PRESETS: on the plate's rim; "ext3:fixed" the ring around it) or a rig
    only: bool = False  # the flight filter takes the external views alone (the under-plate camera still balances)
    miscal: tuple = (0.0, 0.0)  # (mm, deg): the true cameras off their calibration by N(0, .) per axis
    belief: str | None = None  # the plate pose the mounted views are read against (host/host.py pose_at kind; None: the host's own)

    def build(self, plant, camera, seed: int = 0) -> ExtTracker:
        """The tracker on `plant` (camera: its balance/camera.py Camera, for the fixed ring's anchor: the plate top's center at home)."""
        if isinstance(self.rig, ExtRig):
            belief = self.rig
        elif self.rig.endswith(":fixed"):
            belief = ring(np.asarray(camera.center, float) + [0, 0, float(plant.home[2]) + camera.plate_top],
                          spec_of(self.rig[:-6]))
        else:
            belief = preset(self.rig)
        truth = belief if not any(self.miscal) else belief.perturbed(np.random.default_rng([seed, 7]), *self.miscal)
        return ExtTracker(PlantSource(plant), truth, belief, seed)
