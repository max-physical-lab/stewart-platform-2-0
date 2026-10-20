"""The real machine's quantities the host takes as nominal, off by a calibration error (the sensitivity sweep:
docs/catching-frontier.md). Each is the world's, not the host's: the host keeps the nominal model, camera and zeros.

    j0       the drives' rotor inertia × this (the servo model's J0: balance/whatif.py set_j0)
    zero     σ deg: each crank's encoder zero off by N(0, σ) (the homing residual), on top of the level error
    z        mm: pose 0 off in height (the plate top where the host does not think it is)
    cam_mm   σ mm: the camera's mount off by N(0, σ) per axis
    cam_deg  σ deg: the camera's mount turned by N(0, σ) about each axis
    t_ms     ms: each frame's stamped exposure time late by this (the host reads the stamp: balance/sensor.py)
    torque   the drives' torque and power ceilings × this (a what-if, not an error: what saturation costs)

The draws are unit normals from the trial's seed scaled by σ: the same trial under two σ is the same direction,
so a sweep over σ is paired."""

from __future__ import annotations

import copy
import math
from dataclasses import asdict, dataclass, replace

import numpy as np

from balance.camera import Sightline
from balance.sensor import Sensor
from balance.whatif import set_torque


@dataclass(frozen=True)
class WorldErr:
    j0: float = 1.0
    zero: float = 0.0
    z: float = 0.0
    cam_mm: float = 0.0
    cam_deg: float = 0.0
    t_ms: float = 0.0
    torque: float = 1.0

    @classmethod
    def parse(cls, text: str) -> WorldErr:
        """'j0=2,zero=0.5,cam_mm=1' -> WorldErr ('' the nominal world)."""
        kv = (part.split("=") for part in text.split(",") if part)
        return cls(**{k: float(v) for k, v in kv})

    def tag(self) -> str:
        """The non-nominal fields as a file-name part ('' nominal)."""
        nominal = asdict(WorldErr())
        return "".join(f"-{k}{v:g}" for k, v in asdict(self).items() if v != nominal[k])


NOMINAL = WorldErr()


def _rot(w: np.ndarray) -> np.ndarray:
    """The rotation by the vector w (rad: axis × angle)."""
    a = float(np.linalg.norm(w))
    if a == 0:
        return np.eye(3)
    k = w / a
    K = np.array([[0, -k[2], k[1]], [k[2], 0, -k[0]], [-k[1], k[0], 0]])
    return np.eye(3) + math.sin(a) * K + (1 - math.cos(a)) * K @ K


def apply(err: WorldErr, p, sim, sensor, level, seed: int) -> None:
    """The world of a trial set up by catching/stroke.py sensed (the plant at rest at pose 0) made `err`'s: before
    the host's modes read anything."""
    if err == NOMINAL:
        return
    rng = np.random.default_rng([seed, 11])
    u_zero, u_pos, u_rot = rng.standard_normal(p.n), rng.standard_normal(3), rng.standard_normal(3)
    if (err.t_ms or err.cam_mm or err.cam_deg) and not isinstance(sensor, Sensor):
        raise ValueError("the camera's errors are the camera under the plate's: not with external cameras")
    if err.t_ms:
        sensor.spec = replace(sensor.spec, stamp=err.t_ms * 1e-3)
    if err.j0 != 1.0:
        p.set_j0(p.j0 * err.j0)
    if err.torque != 1.0:
        set_torque(p, err.torque)
    if err.zero or err.z:
        sim.level(*level, z=err.z, extra=np.radians(err.zero) * u_zero)
    if err.cam_mm or err.cam_deg:
        cam = copy.copy(sensor.cam)
        Rm = _rot(np.radians(err.cam_deg) * u_rot)
        cam.eye = cam.eye + err.cam_mm * u_pos
        cam.dir, cam.up, cam.right = (Rm @ v for v in (cam.dir, cam.up, cam.right))
        sensor.cam, sensor.sight = cam, Sightline(p.m, cam, p.visual)  # the camera that sees; the host's stays nominal
