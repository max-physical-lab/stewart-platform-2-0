"""The encoders' zero error z (6 crank offsets, rad) and the base's level (2, rad) from the plate IMU alone, at rest. Pure: no hardware.

A still is a hold at rest: its encoders read q, the crank sits at q + z (host/cal/homing.py: the encoder zero error), so the plate
stands at FK(q + z) (kin/crank.py CrankIK, the one FK). The plate IMU reads its specific force in its own frame,
f = k ⊙ (Aᵀ Rᵀ v) + b, with v = rotvec([lx, ly, 0]) e_z the true vertical in the base's frame and R the plate's attitude
(host/cal/imucal.py: A, k, b are the stored calibration and stay fixed here). Gravity sees roll and pitch only, so the six zeros
are seen through the tilt they make at each still, and the level is the base's tilt against gravity: the same two numbers a
still gives, which is why the solve takes several stills at different poses (docs/bringup.md §2, §4.2).

Gauss–Newton on θ = (z, level) with a Gaussian prior on each (z: the prior of host/cal/homing.py; level: 2°, as
host/sense/imu.py SD), the same shape as Homing.solve. `fit_imu` is the other use: with z held (the camera's truth), refit the
IMU's own mount, gains, bias and level (11 values) from the same stills.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from core.rot import rotvec
from host.cal.homing import central_jacobian
from kin.crank import ZERO, pose_rotation

PRIOR_Z = 0.03  # rad per crank: the same reach as host/cal/homing.py PRIOR (the fixture's and magnet's, 1.7°)
PRIOR_LEVEL = float(np.radians(2.0))  # rad: host/sense/imu.py SD["level"]
PRIOR_MOUNT, PRIOR_BIAS, PRIOR_SCALE = float(np.radians(3.0)), 0.05, 0.15  # rad, g, gain: host/sense/imu.py SD
H = 1e-5  # rad: finite-difference step (the model's own precision is ~1e-9 with the Newton tolerance of CrankIK.forward)
EZ = np.array([0.0, 0.0, 1.0])


@dataclass(frozen=True)
class Still:
    """One hold at rest: the encoders' crank angles (rad, read) and the IMU's mean specific force there (g, its own frame)."""

    q: np.ndarray  # (6,)
    f: np.ndarray  # (3,)


class IMUCal:
    """The IMU's fixed calibration: `A` (3×3 sensor axes in the plate's frame, columns), gains `k` (3), biases `ba` (3, g).
    Built from host/cal/imucal.Cal (its `A`, `ka`, `ba`) or directly from numbers."""

    def __init__(self, A, k, ba):
        self.A = np.asarray(A, float).reshape(3, 3)
        self.k = np.asarray(k, float).reshape(3)
        self.ba = np.asarray(ba, float).reshape(3)

    @classmethod
    def of(cls, cal) -> IMUCal:
        return cls(cal.A, cal.ka, cal.ba)


def vertical(level) -> np.ndarray:
    """The true vertical (unit) in the base's frame for the base's tilt `level` = (lx, ly) rad."""
    return rotvec(np.array([float(level[0]), float(level[1]), 0.0])) @ EZ


def predict(ik, cal: IMUCal, q, z, level, guess) -> np.ndarray:
    """(3,) g: the IMU's specific force at rest with the encoders at q, the zero error z, the base's level. `guess`: the pose's start
    for CrankIK.forward (the plate's FK at z = 0 is close)."""
    pose = ik.forward(np.asarray(q, float) + np.asarray(z, float), guess)
    up = pose_rotation(*pose[3:6]).T @ vertical(level)  # the vertical in the plate's frame
    return cal.k * (cal.A.T @ up) + cal.ba


@dataclass
class Solution:
    z: np.ndarray  # (6,) rad: the zero error per crank (added to the encoders' angle)
    level: np.ndarray  # (2,) rad
    cov: np.ndarray  # (8, 8): (z, level) posterior covariance
    resid: np.ndarray  # (3n,) g: the IMU residual at the solution, stills' rows in order
    iters: int = 0
    guesses: list = field(default_factory=list, repr=False)

    @property
    def theta(self) -> np.ndarray:
        return np.concatenate([self.z, self.level])

    @property
    def sd_z(self) -> np.ndarray:
        return np.sqrt(np.diag(self.cov)[:6])

    @property
    def sd_level(self) -> np.ndarray:
        return np.sqrt(np.diag(self.cov)[6:8])


def _guesses(ik, stills) -> list:
    return [ik.forward(np.asarray(s.q, float), ZERO) for s in stills]


def _stack(stills) -> np.ndarray:
    return np.array([np.asarray(s.f, float) for s in stills]).ravel()


def _weights(sd_g, n: int) -> np.ndarray:
    """(3n,) 1/σ per residual; `sd_g` a scalar (g, every still and axis) or (n,) per still."""
    sd = np.broadcast_to(np.asarray(sd_g, float).reshape(-1, 1) if np.ndim(sd_g) else np.asarray(sd_g, float), (n, 3))
    return 1.0 / sd.reshape(-1)


def solve(ik, cal: IMUCal, stills, sd_g=2e-3, prior_z: float = PRIOR_Z, prior_level: float = PRIOR_LEVEL, iters: int = 12) -> Solution:
    """(z, level) that the IMU's stills say, MAP under the priors. `sd_g`: each still's mean's σ (g; a scalar, or one per still)."""
    if len(stills) == 0:
        raise ValueError("imuzero.solve: no stills")
    guesses = _guesses(ik, stills)
    y = _stack(stills)
    w = _weights(sd_g, len(stills))
    P0 = np.diag(np.r_[np.full(6, 1 / prior_z**2), np.full(2, 1 / prior_level**2)])

    def model(theta):
        z, lev = theta[:6], theta[6:8]
        return np.concatenate([predict(ik, cal, s.q, z, lev, g) for s, g in zip(stills, guesses, strict=True)])

    theta = np.zeros(8)
    used = 0
    for _ in range(iters):
        used += 1
        r = w * (y - model(theta))
        J = central_jacobian(model, theta, H) * w[:, None]
        step = np.linalg.solve(J.T @ J + P0, J.T @ r - P0 @ theta)
        theta = theta + step
        if np.abs(step).max() < 1e-10:
            break
    J = central_jacobian(model, theta, H) * w[:, None]
    cov = np.linalg.inv(J.T @ J + P0)
    return Solution(theta[:6].copy(), theta[6:8].copy(), cov, y - model(theta), used, guesses)


def pose_sd(ik, sol: Solution, sp) -> np.ndarray:
    """1σ of the plate's pose (mm, deg) at setpoint `sp` that the solution's covariance leaves: the host's FK(IK(sp) + z) with z's
    covariance pushed through its Jacobian (host/cal/homing.py `residual_pose`, here on the same CrankIK)."""
    q = ik.solve(np.asarray(sp, float), ZERO)
    f = lambda zz: ik.forward(q + zz, np.asarray(sp, float))
    J = central_jacobian(f, sol.z, H)
    return np.sqrt(np.diag(J @ sol.cov[:6, :6] @ J.T))


def fit_imu(ik, cal: IMUCal, stills, z, sd_g=2e-3, level0=(0.0, 0.0), iters: int = 12) -> tuple[IMUCal, np.ndarray, np.ndarray]:
    """The IMU's own calibration refit with the zero error `z` held (the camera's truth): A = A0·rotvec(mount), k = 1 + s, ba, and the
    level. Returns (IMUCal, level (2,), the 11×11 covariance over (mount, scale, bias, level)). Priors: host/sense/imu.py SD (mount 3°,
    scale 0.15, bias 0.05 g, level 2°)."""
    z = np.asarray(z, float)
    guesses = _guesses(ik, stills)
    y = _stack(stills)
    w = _weights(sd_g, len(stills))
    A0 = cal.A
    P0 = np.diag(np.r_[np.full(3, 1 / PRIOR_MOUNT**2), np.full(3, 1 / PRIOR_SCALE**2), np.full(3, 1 / PRIOR_BIAS**2), np.full(2, 1 / PRIOR_LEVEL**2)])

    def unpack(p):
        return IMUCal(A0 @ rotvec(p[0:3]), 1.0 + p[3:6], p[6:9]), p[9:11]

    def model(p):
        c, lev = unpack(p)
        return np.concatenate([predict(ik, c, s.q, z, lev, g) for s, g in zip(stills, guesses, strict=True)])

    p = np.zeros(11)
    p[9:11] = level0
    for _ in range(iters):
        r = w * (y - model(p))
        J = central_jacobian(model, p, H) * w[:, None]
        step = np.linalg.solve(J.T @ J + P0, J.T @ r - P0 @ p)
        p = p + step
        if np.abs(step).max() < 1e-10:
            break
    J = central_jacobian(model, p, H) * w[:, None]
    c, lev = unpack(p)
    return c, lev, np.linalg.inv(J.T @ J + P0)


def tilt_deg(ik, q_a, z_a, q_b, z_b, guess=ZERO) -> float:
    """deg between the plate's vertical under (q_a + z_a) and under (q_b + z_b): the residual tilt the zero error leaves at one pose."""
    pa = ik.forward(np.asarray(q_a, float) + z_a, guess)
    pb = ik.forward(np.asarray(q_b, float) + z_b, guess)
    ua = pose_rotation(*pa[3:6])[:, 2]
    ub = pose_rotation(*pb[3:6])[:, 2]
    return float(np.degrees(np.arccos(np.clip(ua @ ub, -1.0, 1.0))))
