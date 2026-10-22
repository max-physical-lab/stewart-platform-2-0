"""The encoders' zero error z (6 crank offsets, rad), solved from what the plate is seen to do.

The crank sits at q + z when its encoder reads q (host/machine.py SimMachine.zero). The host commands q = IK(sp) −
trim, so the plate stands at FK(IK(sp) + z − trim) for a setpoint sp: a pose the host does not know. Two kinds of
observation fix z (Gauss–Newton on the same FK/IK the host uses, balance/kin.py CrankIK):
- `tilt`: the plate's normal (x, y components, rad) at a setpoint. A ball at rest on a plate that is level, or one
  rolling at a (ident/level.py), says it. 2 numbers a pose, about gravity: the modes' error that matters most.
- `pose`: the plate's whole pose (mm, deg) in the camera's frame, from a marker on it (ident/marker.py). 6 a pose.
Tilt alone cannot see the translation or yaw part of z (it moves the plate level); `covariance` says by how much
(docs/bringup.md §2). The prior N(0, prior²) keeps the solve bounded there.
"""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np

from balance.kin import ZERO, CrankIK, pose_rotation

PRIOR = 0.03  # rad per crank (1.7°): the fixture's and magnet's reach; the Monte Carlo's ±1.5° tilt is ~0.02 here
H = 1e-4  # rad: the finite-difference step in z


def central_jacobian(f, z, h: float = H) -> np.ndarray:
    """The Jacobian of f at z by central differences with step h (column i: d f / d z_i)."""
    return np.stack([(f(z + h * e) - f(z - h * e)) / (2 * h) for e in np.eye(len(z))], 1)


@dataclass
class Homing:
    ik: CrankIK
    prior: float = PRIOR
    rows: list = field(default_factory=list)  # (kind, sp, trim, meas, sd)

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

    def level_setpoint(self, base, z, trim=None) -> np.ndarray:
        """base with its roll and pitch moved to where the plate stands level (what a ball held at rest finds)."""
        sp = np.asarray(base, float).copy()
        for _ in range(8):
            n = self.normal(sp, z, trim)
            J = np.stack([(self.normal(sp + 0.01 * e, z, trim) - n) / 0.01 for e in np.eye(6)[3:5]], 1)
            step = np.linalg.solve(J, -n)
            sp[3:5] += step
            if np.abs(step).max() < 1e-7:
                break
        return sp

    def add_tilt(self, sp, n_xy, sd: float, trim=None) -> None:
        """The plate at setpoint sp had normal (n_x, n_y) (rad; 0: level) ± sd, per component."""
        self.rows.append(("tilt", np.asarray(sp, float), trim, np.asarray(n_xy, float), np.full(2, float(sd))))

    def add_pose(self, sp, pose, sd, trim=None) -> None:
        """The plate stood at pose (mm, deg) ± sd (6, or one number) at setpoint sp."""
        self.rows.append(("pose", np.asarray(sp, float), trim, np.asarray(pose, float), np.broadcast_to(sd, 6).astype(float)))

    def _model(self, z) -> np.ndarray:
        out = []
        for kind, sp, trim, _, _ in self.rows:
            p = self.stands(sp, z, trim)
            out.append(pose_rotation(*p[3:])[:2, 2] if kind == "tilt" else p)
        return np.concatenate(out) if out else np.zeros(0)

    def _jac(self, z) -> np.ndarray:
        return central_jacobian(self._model, z)

    def solve(self, z0=None, iters: int = 8) -> tuple[np.ndarray, np.ndarray]:
        """(z, covariance 6×6): the MAP estimate under the prior, from every row added."""
        z = np.zeros(self.ik.n) if z0 is None else np.asarray(z0, float).copy()
        y = np.concatenate([r[3] for r in self.rows])
        w = 1 / np.concatenate([r[4] for r in self.rows]) ** 2
        P0 = np.eye(len(z)) / self.prior ** 2
        for _ in range(iters):
            J = self._jac(z)
            A = J.T @ (w[:, None] * J) + P0
            step = np.linalg.solve(A, J.T @ (w * (y - self._model(z))) - P0 @ z)
            z = z + step
            if np.abs(step).max() < 1e-9:
                break
        J = self._jac(z)
        return z, np.linalg.inv(J.T @ (w[:, None] * J) + P0)

    def residual_tilt(self, sp, z, cov, trim=None) -> np.ndarray:
        """1σ of the plate's tilt (deg, x and y) at setpoint sp that z's covariance leaves."""
        f = lambda zz: self.normal(sp, zz, trim)  # noqa: E731
        J = central_jacobian(f, z)
        return np.degrees(np.sqrt(np.diag(J @ cov @ J.T)))

    def residual_pose(self, sp, z, cov, trim=None) -> np.ndarray:
        """1σ of the plate's pose (mm, deg) at setpoint sp that z's covariance leaves."""
        f = lambda zz: self.stands(sp, zz, trim) - np.asarray(sp, float)  # noqa: E731
        J = central_jacobian(f, z)
        return np.sqrt(np.diag(J @ cov @ J.T))
