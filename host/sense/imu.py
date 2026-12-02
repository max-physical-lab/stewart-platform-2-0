"""PlateIMU: accelerometers on the plate, as a source of the identification core (host/cal/geomsolve.py). At rest an
accelerometer reads the specific force, +1 g along the true vertical: in its own frame the vertical turned by the plate's attitude
and by its mount. It sees the plate's roll and pitch against gravity, never its position or its yaw about the vertical, so a still
is placed by the encoders or the camera and the IMUs add what neither has: where level is.

    level   (2)    the base against gravity: the true vertical in the base's frame is rotvec([lx, ly, 0]) e_z (rad). The one
                   number the camera and the cranks cannot give (the camera's frame is the base's); Balance's level is this
    mount   (3 n)  each IMU's frame on the plate, a small rotation from the plate's axes (rotvec, rad)   refit: an IMU remounted
    bias    (3 n)  each accelerometer's offset (g)                                                     refit: a new IMU, or with temperature

An observation is one still's mean specific force per IMU ((n, 3), g, the mean of the samples at rest) and its sigma. The gyros'
rates are a live estimate's, not a still's (an identification at rest sees no rate); they come with the hardware's stream.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from core.rot import rotvec
from kin.crank import pose_rotation

from . import NotPlaceable

SD = {"level": np.radians(2.0), "mount": np.radians(3.0), "bias": 0.05}
EZ = np.array([0.0, 0.0, 1.0])


@dataclass(frozen=True)
class ImuObs:
    f: np.ndarray  # (n, 3) g: each IMU's mean specific force at rest, in its own frame
    sd_g: float = 2e-3  # g: a mean's sigma (a MEMS accelerometer's ~0.1-0.3 mg/sqrt(Hz) noise over a second, and its nonlinearity)

    @property
    def sd(self) -> float:
        """The residual's unit: its sigma in g."""
        return self.sd_g


class PlateIMU:
    name = "imu"
    robust = True  # one of many noisy observations: the core's loss is robust (host/cal/geomsolve.py)

    def __init__(self, n: int):
        self.n = int(n)

    # ---- the blocks ----
    def sizes(self) -> dict[str, int]:
        return {"level": 2, "mount": 3 * self.n, "bias": 3 * self.n}

    def sd(self, block: str) -> np.ndarray:
        return np.full(self.sizes()[block], float(SD[block]))

    def zeros(self) -> dict[str, np.ndarray]:
        return {b: np.zeros(k) for b, k in self.sizes().items()}

    def touch(self, block: str, obs: ImuObs) -> np.ndarray:
        """(rows, block size) bool: level moves every IMU's rows; an IMU's mount and bias its own three."""
        rows, size = 3 * self.n, self.sizes()[block]
        if block == "level":
            return np.ones((rows, size), bool)
        t = np.zeros((rows, size), bool)
        for i in range(self.n):
            t[3 * i : 3 * i + 3, 3 * i : 3 * i + 3] = True
        return t

    # ---- the model ----
    def vertical(self, p: dict) -> np.ndarray:
        """The true vertical (unit) in the base's frame."""
        lx, ly = np.asarray(p["level"], float)
        return rotvec(np.array([lx, ly, 0.0])) @ EZ

    def predict(self, pose, p: dict) -> np.ndarray:
        """(n, 3) g: each IMU's specific force at rest with the plate at `pose` (mm, deg)."""
        Rp = pose_rotation(*np.asarray(pose, float)[3:6])
        up = Rp.T @ self.vertical(p)  # the vertical in the plate's frame
        m, b = np.asarray(p["mount"], float).reshape(self.n, 3), np.asarray(p["bias"], float).reshape(self.n, 3)
        return np.array([rotvec(m[i]).T @ up for i in range(self.n)]) + b

    def residual(self, pose, p: dict, obs: ImuObs) -> np.ndarray:
        return ((self.predict(pose, p) - np.asarray(obs.f, float)) / obs.sd_g).ravel()

    def estimate(self, obs: ImuObs, p: dict, guess=None) -> tuple[np.ndarray, np.ndarray]:
        """Not a pose: an IMU sees roll and pitch only (the core then places the still by the next source or the encoders)."""
        raise NotPlaceable("an IMU sees the plate's roll and pitch against gravity, not its pose")
