"""Rigid-body dynamics of the whole platform in crank coordinates q (rad,
relative to the CAD angle), from the twin's own kinematics (the retired JS dynamics,
ported to Python, the same finite differences: tests/test_mech_dynamics.py pins it):

  M(q) q̈ + h(q, q̇) = τ − g(q)

M = Σ_bodies (m·J_vᵀJ_v + J_ωᵀ I_w J_ω) + diag(drive inertia), where J_v, J_ω
map crank rates to each body's centroid velocity and angular velocity
(cranks, yokes, rods, forks, mounts, plate + payload: every body moves as the
closed chain dictates); g = ∂V/∂q from the same Jacobians. Body Jacobians
come from central differences in pose space through the exact IK (the 12
neighbors solved as one batch), x = FK(q) by Newton.
h = Coriolis/centrifugal torques. With pose x as coordinates, each body's bias
acceleration (its acceleration at ẍ = 0) is the second derivative along the
line x + ẋ·t, by a central second difference; the same for the cranks (β_q).
From the virtual work of the bodies (Newton–Euler, incl. ω × Iω) and the
drive inertia D on q:
  h = Jxᵀ·h_x − Jxᵀ·M_x·Jx·β_q,   h_x = Σ m·J_vᵀ·β_v + J_ωᵀ·(I·β_ω + ω × I·ω)

The host's model of the same machine is MuJoCo's (host/rules/dynamics.py: the tree
reduced through the welds, B-rep masses); tests/test_mech_dynamics.py measured
the two apart by M ≤ 1.7e-3, g ≤ 2.6e-3, h ≤ 2.5e-3, Jq < 1e-4 relative (tests/test_rigid_model_match.py).
"""

from __future__ import annotations

import numpy as np

from space.legkin import compose, pose_T
from core.angle import DEG
from kin.crank import CrankIK
from space.tracked_platform import Platform

from twin.massmodel import Mech
from core.units import G_M as G

H = np.full(6, 1e-3)  # FD step, pose units (mm, deg)
SI = np.array([1e-3, 1e-3, 1e-3, DEG, DEG, DEG])  # pose unit -> m, rad


class ReachBoundary(ValueError):
    """A pose the model samples (the pose or a finite-difference neighbor) has a leg
    that cannot close: the pose is at the edge of reach."""

    def __init__(self, message: str):
        super().__init__(f"reach boundary: {message}")


def _vee(D):
    """Axial vector of the skew part of D (…×3×3), halved: (D − Dᵀ)/2 -> ω."""
    return np.stack([D[..., 2, 1] - D[..., 1, 2], D[..., 0, 2] - D[..., 2, 0], D[..., 1, 0] - D[..., 0, 1]], -1) / 2


class Dynamics:
    """M, g, h at a pose of platform P (its IK branch and last joint vector: each
    pose is solved from P's state, as space/legkin.py's IK from P's last q)."""

    def __init__(self, P: Platform, mech: Mech):
        self.P, self.mech = P, mech
        self._kin = CrankIK(
            P.rig
        )  # the analytic leg Jacobian: the same leg equation crank_q solves (kin/crankkernel.py)
        props = [b for leg in mech.legs for b in leg] + [mech.platform]
        self.m = np.array([b.m for b in props])
        self.c = np.array([b.c for b in props])  # mm, CAD
        self.I = np.array([b.I for b in props]) * 1e-6  # kg·m², CAD
        self.n_bodies = sum(map(len, mech.legs))  # leg bodies: crank … fork, then the mount (rig.bodies)
        if [len(leg) for leg in mech.legs] != [6] * len(P.mounts[0]) or P.legs.P.shape[1] != 6:
            raise ValueError("want six bodies a leg, the mount last (rig.bodies: crank … fork, mount)")

    def _ik(self, poses):
        """(ok B, joint vectors B×6×6, plate (R, t) B, mounts (R, t) B×6) at poses B×6."""
        P = self.P
        Tp = pose_T(poses, P.center)
        Tm = compose((Tp[0][:, None], Tp[1][:, None]), (P.mounts[0][None], P.mounts[1][None]))
        r = P.legs.solve(Tm, P.last_q(), P.branches)
        return r["ok"].all(-1), r["q"], Tp, Tm

    def _solve(self, poses):
        """(ok B, crank q B×6, body R B×37×3×3, centroid m B×37×3) at poses B×6."""
        ok, q, Tp, Tm = self._ik(poses)
        B, n = len(poses), self.n_bodies
        R, t = self.P.legs.forward(q)  # B×6×6 bodies: crank … fork, then the bolted mount
        R = np.concatenate([R[:, :, :5], Tm[0][:, :, None]], 2).reshape(B, n, 3, 3)
        t = np.concatenate([t[:, :, :5], Tm[1][:, :, None]], 2).reshape(B, n, 3)
        home = self.P.home
        Rp, tp = compose(Tp, (home[0][None], home[1][None]))
        R, t = np.concatenate([R, Rp[:, None]], 1), np.concatenate([t, tp[:, None]], 1)
        cen = (np.einsum("bjkl,jl->bjk", R, self.c) + t) * 1e-3
        return ok, q[:, :, 0], R, cen

    def crank_q(self, pose) -> np.ndarray | None:
        """Crank angles at a pose (IK only), or None if a leg cannot close."""
        ok, q, _, _ = self._ik(np.asarray(pose, float)[None])
        return q[0, :, 0] if ok[0] else None

    @staticmethod
    def _neighbors(pose) -> np.ndarray:
        """pose ± H along each axis: the 6 plus, then the 6 minus."""
        d = np.diag(H)
        return np.concatenate([pose + d, pose - d])

    @staticmethod
    def _jacobian(ok, q, pose) -> np.ndarray:
        """dq/dx (SI) by central differences of the batch at pose ± H: the model's Jq (the body Jacobians)."""
        if not ok.all():
            raise ReachBoundary(f"a leg cannot close next to pose {list(pose)}")
        return ((q[:6] - q[6:]) / (2 * H * SI)[:, None]).T

    def fk(self, q, guess) -> np.ndarray:
        """The pose with crank angles q, by Newton from `guess` on the analytic leg Jacobian (kin/crankkernel.py
        fill_jacobian: the leg equation crank_q solves). A function of (q, guess) only: no chord, no caller Jacobian."""
        q = np.asarray(q, float)
        x = np.array(guess, float)
        for _ in range(12):
            s = self.crank_q(x)
            if s is None:
                raise RuntimeError(f"FK left the workspace at {list(x)}")
            err = q - s
            if np.abs(err).max() < 1e-10:
                return x
            Jq = self._kin.jacobian(x) / SI[None, :]  # dq/dx in SI (kin's is per mm, per deg)
            x = x + np.linalg.solve(Jq, err) / SI
        raise RuntimeError(f"FK did not converge for q={list(q)}")

    def _bias(self, pose, xd, Jv, Jw, Iw) -> tuple[np.ndarray, np.ndarray]:
        """Velocity-product generalized force in pose coordinates (SI) and the crank bias
        acceleration β_q, at pose rate xd (pose units/s)."""
        m = np.abs(xd).max()
        if not m > 0:
            return np.zeros(6), np.zeros(len(self.P.mounts[0]))
        dt = 0.05 / m  # a 0.05 mm/deg step along the motion
        ok, q, R, c = self._solve(np.stack([pose + (1 * xd) * dt, pose, pose + (-1 * xd) * dt]))
        if not ok.all():
            raise ReachBoundary("a leg cannot close at a sampled pose")
        bq = (q[0] - 2 * q[1] + q[2]) / dt**2
        bv = (c[0] - 2 * c[1] + c[2]) / dt**2
        R0T = np.swapaxes(R[1], -1, -2)
        bw = _vee(((R[0] - 2 * R[1] + R[2]) / dt**2) @ R0T)
        w = _vee(((R[0] - R[2]) / (2 * dt)) @ R0T)
        Iwv, Ib = np.einsum("jkl,jl->jk", Iw, w), np.einsum("jkl,jl->jk", Iw, bw)
        tq = Ib + np.cross(w, Iwv)
        hx = np.einsum("j,jak,jk->a", self.m, Jv, bv) + np.einsum("jak,jk->a", Jw, tq)
        return hx, bq

    def model(self, pose, qd=None) -> dict:
        """M(q), g(q) and, given crank rates qd (rad/s), h(q, q̇) at a pose (crank
        coordinates, SI: kg·m², N·m); Jq = dq/dx, Jx = its inverse (ẋ = Jx q̇),
        Mx, gx in pose coordinates."""
        pose = np.asarray(pose, float)
        ok, q, R, c = self._solve(self._neighbors(pose))  # one set of ±H: crank and body Jacobians
        Jq = self._jacobian(ok, q, pose)
        Jx = np.linalg.inv(Jq)
        s = (2 * H * SI)[None, :, None]
        Jv = np.swapaxes(c[:6] - c[6:], 0, 1) / s  # 37×6×3
        Jw = _vee(R[:6] @ np.swapaxes(R[6:], -1, -2))  # R⁺R⁻ᵀ ≈ I + 2h·[ω]: ω = vee/(2h)
        Jw = np.swapaxes(Jw, 0, 1) / s
        Iw = R[0] @ self.I @ np.swapaxes(R[0], -1, -2)  # world, at the first neighbor (as the JS)
        gx = G * (self.m[:, None] * Jv[:, :, 2]).sum(0)
        Mx = np.einsum("j,jak,jck->ac", self.m, Jv, Jv) + np.einsum("jak,jkl,jcl->ac", Jw, Iw, Jw)
        Mq = Jx.T @ Mx @ Jx
        M = Mq + self.mech.drive_inertia * np.eye(len(Mq))
        h = np.zeros(len(Mq))
        if qd is not None:
            hx, bq = self._bias(pose, (Jx @ np.asarray(qd, float)) / SI, Jv, Jw, Iw)
            h = Jx.T @ hx - Mq @ bq
        return {"M": M, "g": Jx.T @ gx, "h": h, "Jq": Jq, "Jx": Jx, "Mx": Mx, "gx": gx}

    def potential(self, pose) -> float:
        """Gravitational potential (J) at a pose."""
        ok, _, _, c = self._solve(np.asarray(pose, float)[None])
        if not ok.all():
            raise ReachBoundary("a leg cannot close at a sampled pose")
        return float((self.m * G * c[0, :, 2]).sum())
