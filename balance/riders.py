"""Contact proxies riding a joint the model lumps away, posed from their two
bodies before MuJoCo collides them (twin/proxies.py `rider`).

rod_yoke turns on the rod about Rr, a joint the model does not have (the
yoke is lumped into the rod: twin/mjcf.py LUMP; a dof would change the
topology host/dynamics.py reduces). Its R2 axis is ⊥ Rr and ⊥ R3, and R3
is fixed in the plate, so at any instant R2 lies along rod axis × R3 axis:
the yoke's turn from its build pose is the angle that direction has turned
about the rod axis, read off the two bodies' frames. The proxy is the hull
of the yoke and its half-turn, so the turn counts mod 180° (the cross
product's sign is free). Where the two axes align (a gimbal singularity)
the direction is undefined and a proxy keeps its last turn. MuJoCo sees a
rider's geom moved, not its spin: a contact's damping and friction miss the
yoke's own turn about Rr (they see it ride the rod).
A rider is `<numeric name="rider:<geom>:<other body>">` (p, w: the turning
axis in the geom's body frame, m and unit; e: the other axis in the other
body's frame); its geom's pos/quat are rewritten in the model, from its
build pose: written at its body's origin (twin/proxies.py), a mesh geom
compiles to its mesh's frame (mesh_pos, mesh_quat), which placing leaves
alone, so any number of Riders on one model agree. `place(d)`
reads the bodies' frames as `d` has them: after mj_kinematics of the qpos
about to be collided (balance/plant.py: before every mj_step and mj_forward).
"""

from __future__ import annotations

import mujoco
import numpy as np

SINGULAR = 1e-6  # |rod axis × R3 axis| (sine of their angle) below this: no direction


class Riders:
    def __init__(self, m: mujoco.MjModel):
        rows = [(k, m.numeric(k).name.split(":")) for k in range(m.nnumeric)
                if m.numeric(k).name.startswith("rider:")]
        self.m, self.n = m, len(rows)
        self.geom = np.array([m.geom(name[1]).id for _, name in rows], int)
        self.body = m.geom_bodyid[self.geom]
        self.other = np.array([m.body(name[2]).id for _, name in rows], int)
        data = np.array([m.numeric_data[m.numeric_adr[k]:m.numeric_adr[k] + 9] for k, _ in rows]).reshape(-1, 9)
        p, w, self.e = data[:, :3], data[:, 3:6], data[:, 6:9]  # e: the other axis, other body's frame
        d = mujoco.MjData(m)
        mujoco.mj_kinematics(m, d)  # qpos0: every rider at its build pose
        e_body = np.einsum("nji,nj->ni", d.xmat[self.body].reshape(-1, 3, 3),
                           np.einsum("nij,nj->ni", d.xmat[self.other].reshape(-1, 3, 3), self.e))
        u0 = np.cross(w, e_body)
        if self.n and np.linalg.norm(u0, axis=1).min() < SINGULAR:
            raise ValueError("a rider's two axes align at its build pose")
        u0 /= np.linalg.norm(u0, axis=1)[:, None]
        # with v = w × e (body frame): cos θ ∝ u0·v = −e·(w × u0), sin θ ∝ w·(u0 × v) = e·u0; with
        # Z = (other frame)ᵀ·(body frame): (cos θ, sin θ)·|v| = K·vec(Z), K[t, 3i + j] = e_i·U_jt
        U = np.stack([-np.cross(w, u0), u0], axis=2)  # (n, 3, 2)
        self.K = np.einsum("ni,njt->ntij", self.e, U).reshape(-1, 2, 9)
        if (m.geom_type[self.geom] != mujoco.mjtGeom.mjGEOM_MESH).any():
            raise ValueError("a rider is a mesh geom")
        mesh = m.geom_dataid[self.geom]
        self.q0 = m.mesh_quat[mesh].copy()  # the build pose, whatever placing did to geom_quat
        self.qw = np.zeros((self.n, 4))  # [0, w] ⊗ q0: rotation by θ about w is cos(θ/2)·q0 + sin(θ/2)·qw
        for k in range(self.n):
            mujoco.mju_mulQuat(self.qw[k], np.r_[0.0, w[k]], self.q0[k])
        a = m.mesh_pos[mesh] - p
        along = np.einsum("ni,ni->n", w, a)[:, None] * w
        self.p0, self.pc, self.ps = p + along, a - along, np.cross(w, a)  # pos = p0 + cos θ·pc + sin θ·ps
        self.moves = bool(np.abs(self.pc).max(initial=0) > 1e-7)  # a geom off its axis (a hull's centre is on it)
        self.h = np.tile([1.0, 0.0], (self.n, 1))  # (cos θ/2, sin θ/2) last placed

    def __bool__(self) -> bool:
        return self.n > 0

    def place(self, d: mujoco.MjData) -> None:
        """Each rider's geom turned to where its joint is in `d`'s body frames
        (a few batched operations: it runs before every step)."""
        xm = d.xmat
        Z = np.matmul(xm[self.other].reshape(-1, 3, 3).transpose(0, 2, 1), xm[self.body].reshape(-1, 3, 3))
        cs = np.matmul(self.K, Z.reshape(-1, 9, 1))[:, :, 0]  # (cos θ, sin θ)·|w × e|
        cs *= np.copysign(1.0, cs[:, :1])  # mod 180°: θ in (−90°, 90°]
        r = np.hypot(cs[:, 0], cs[:, 1])
        h = cs.copy()
        h[:, 0] += r  # ∝ (1 + cos θ, sin θ) ∝ (cos θ/2, sin θ/2)
        h /= np.maximum(np.hypot(h[:, 0], h[:, 1]), 1e-300)[:, None]  # 0 only where r is (held below)
        held = r < SINGULAR
        if held.any():
            h[held] = self.h[held]
        self.h = h
        self.m.geom_quat[self.geom] = h[:, :1] * self.q0 + h[:, 1:] * self.qw
        if self.moves:
            c, s = h[:, :1] ** 2 - h[:, 1:] ** 2, 2 * h[:, :1] * h[:, 1:]
            self.m.geom_pos[self.geom] = self.p0 + c * self.pc + s * self.ps


def pose(m: mujoco.MjModel, d: mujoco.MjData, riders: Riders) -> None:
    """Riders placed for d's qpos and the kinematics redone (geoms where they
    are): for a model stepped outside balance/plant.py, before every step
    and every query."""
    mujoco.mj_kinematics(m, d)
    if riders:
        riders.place(d)
        mujoco.mj_kinematics(m, d)
