"""The encoders' zero error z (6 crank offsets, rad) and what it does to the plate.

The crank sits at q + z when its encoder reads q (host/emu/cmachine.py CMachine.set_zero). The host commands q = IK(sp) -
trim, so the plate stands at FK(IK(sp) + z - trim) for a setpoint sp: a pose the host does not know. `stands` is that pose; `residual_pose`
and `residual_tilt` propagate a zero's covariance (the vision zero's: host/camera/visionzero.py, ident/step_zero.py) to the plate's pose at a
setpoint, on the same FK/IK the host uses (kin/crank.py CrankIK).
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np

from kin.crank import ZERO, CrankIK, pose_rotation

H = 1e-4  # rad: the finite-difference step in z


def central_jacobian(f, z, h: float = H) -> np.ndarray:
    """The Jacobian of f at z by central differences with step h (column i: d f / d z_i)."""
    return np.stack([(f(z + h * e) - f(z - h * e)) / (2 * h) for e in np.eye(len(z))], 1)


@dataclass
class Homing:
    ik: CrankIK

    def __post_init__(self) -> None:
        self.q0 = self.ik.solve(ZERO, np.zeros(self.ik.n))
        self._q: dict[bytes, np.ndarray] = {}

    def _crank(self, sp) -> np.ndarray:
        key = np.asarray(sp, float).tobytes()
        if key not in self._q:
            self._q[key] = self.ik.solve(sp, self.q0)
        return self._q[key]

    def stands(self, sp, z, trim=None) -> np.ndarray:
        """The plate's pose (mm, deg) for setpoint sp with zero error z and the host's trim."""
        q = self._crank(sp) + z - (0.0 if trim is None else trim)
        return self.ik.forward(q, np.asarray(sp, float))

    def normal(self, sp, z, trim=None) -> np.ndarray:
        return pose_rotation(*self.stands(sp, z, trim)[3:])[:2, 2]

    def residual_tilt(self, sp, z, cov, trim=None) -> np.ndarray:
        """1σ of the plate's tilt (deg, x and y) at setpoint sp that z's covariance leaves."""
        f = lambda zz: self.normal(sp, zz, trim)
        J = central_jacobian(f, z)
        return np.degrees(np.sqrt(np.diag(J @ cov @ J.T)))

    def residual_pose(self, sp, z, cov, trim=None) -> np.ndarray:
        """1σ of the plate's pose (mm, deg) at setpoint sp that z's covariance leaves."""
        f = lambda zz: self.stands(sp, zz, trim) - np.asarray(sp, float)
        J = central_jacobian(f, z)
        return np.sqrt(np.diag(J @ cov @ J.T))
