"""The host's model of the machine's dynamics, in crank coordinates (MuJoCo).

    M(q)·q̈ + h(q, q̇) + g(q) = τ     (crank torques; SI: kg·m², N·m, rad)

The host plans motion within what the drives can do (host/plan.py) and
needs these where the platform is. It reads them off its own copy of the
MuJoCo model (web/assets/stewart.xml, the drive inertia as the cranks'
armature as balance/plant.py builds it; no ball): the tree's mass matrix
and bias forces, reduced onto the cranks through the loop closures.

The 18 connect rows (each rod tip on its plate socket) tie the 24 tree dofs
to the 6 cranks: Jc·v = 0. With v = T·q̇, T = [I; −Jc_o⁻¹·Jc_a] (a: the
cranks, o: the plate's free joint and the passive leg joints),
    M = Tᵀ·M_tree·T,   g = Tᵀ·bias(q, 0),
    h = Tᵀ·(bias(q, v) − bias(q, 0) + M_tree·Ṫq̇),   Ṫq̇ = [0; −Jc_o⁻¹·J̇c·v]
(J̇c·v from mj_jacDot). A configuration: the plate where the pose puts it,
the cranks from the IK, the passive joints by Gauss–Newton on each loop
from the last configuration (their branch carries over; the cranks' is
the pose-0 branch by name, balance/kin.py). Jq = dq/dx (pose in
SI: m, rad) from T's plate rows: the free joint's linear velocity is the
pose's, its angular velocity (body frame) maps to the Euler rates through
R and E (balance/kin.py euler_rates).
tests/test_host_motion.py pins M, g, h to web/sim/dynamics.js.
"""

from __future__ import annotations

from pathlib import Path

import mujoco
import numpy as np

from balance.kin import CrankIK, euler_rates, pose_rotation
from balance.params import drive
from balance.plant import ASSETS
from balance.servo import load

CLOSE_M = 1e-9  # loop closure, m (the floor is ~3e-13: the MJCF's 12 digits vs rig.json)


class ReachBoundary(ValueError):
    """The pose, or a finite-difference neighbor, has a leg that cannot close."""


class Dynamics:
    def __init__(self, rig: dict, xml: Path = ASSETS / "stewart.xml"):
        spec = mujoco.MjSpec.from_file(str(xml))
        self.servo, fixed = load()  # the fitted drive (its budget: host/plan.py)
        self.j0 = fixed["j0"]
        self.drive = drive(rig, self.j0)
        names = [j["name"] for j in rig["legs"][0]["joints"][:3]]  # crank, then the passive pair
        for j in spec.joints:
            if j.name.rstrip("0123456789") == names[0]:
                j.armature = self.drive["inertia"]
        self.m = spec.compile()
        self.m.opt.disableflags |= mujoco.mjtDisableBit.mjDSBL_CONTACT  # no contacts in the model: the proxies'
        #   pairs (twin/proxies.py) only cost its mj_forward (12.7 -> 24.1 µs) and their riders are not posed here
        self.d = mujoco.MjData(self.m)
        self.ik, self.n = CrankIK(rig), len(rig["legs"])
        m, n = self.m, self.n
        dof = lambda name: m.jnt_dofadr[m.joint(name).id]  # noqa: E731
        self.crank = np.array([dof(f"{names[0]}{i}") for i in range(n)])
        self.passive = np.array([[dof(f"{names[k]}{i}") for k in (1, 2)] for i in range(n)])
        self.passive_adr = np.array([[m.jnt_qposadr[m.joint(f"{names[k]}{i}").id] for k in (1, 2)]
                                   for i in range(n)])
        self.crank_adr = np.array([m.jnt_qposadr[m.joint(f"{names[0]}{i}").id] for i in range(n)])
        plate = m.joint("plate")
        self.plate_q, self.plate_v = plate.qposadr[0], plate.dofadr[0]
        self.other = np.array([i for i in range(m.nv) if i not in set(self.crank)])
        self.tips = [(m.site(f"tip{i}").id, m.site(f"up{i}").id) for i in range(n)]
        self.center = self.ik.center * 1e-3

    # ---- configuration ----
    def _loops(self) -> tuple[np.ndarray, np.ndarray]:
        """(residual (3n,), Jc (3n, nv)) of the connect rows at the current qpos."""
        m, d = self.m, self.d
        mujoco.mj_kinematics(m, d)
        mujoco.mj_comPos(m, d)
        r, J = np.zeros(3 * self.n), np.zeros((3 * self.n, m.nv))
        ja, jb = np.zeros((3, m.nv)), np.zeros((3, m.nv))
        for i, (a, b) in enumerate(self.tips):
            r[3 * i:3 * i + 3] = d.site_xpos[a] - d.site_xpos[b]
            mujoco.mj_jacSite(m, d, ja, None, a)
            mujoco.mj_jacSite(m, d, jb, None, b)
            J[3 * i:3 * i + 3] = ja - jb
        return r, J

    def place(self, pose) -> tuple[np.ndarray, np.ndarray]:
        """Put the model at `pose` (mm, deg): (crank angles, Jc there);
        ReachBoundary if a leg cannot close (the model stays where it was)."""
        q, ok = self.ik.reach(pose)
        if not ok.all():
            raise ReachBoundary(f"pose {list(pose)}: leg {np.where(~ok)[0].tolist()} cannot close")
        d = self.d
        before = d.qpos.copy()
        d.qpos[self.crank_adr] = q
        quat = np.zeros(4)
        mujoco.mju_mat2Quat(quat, pose_rotation(*pose[3:]).ravel())
        d.qpos[self.plate_q:self.plate_q + 7] = [*(self.center + np.asarray(pose[:3]) * 1e-3), *quat]
        for _ in range(20):
            r, J = self._loops()
            if np.abs(r).max() < CLOSE_M:
                return q, J
            for i in range(self.n):  # each loop on its own two passive joints
                rows = slice(3 * i, 3 * i + 3)
                dq = np.linalg.lstsq(J[rows][:, self.passive[i]], -r[rows], rcond=None)[0]
                d.qpos[self.passive_adr[i]] += dq
        d.qpos[:] = before
        self._loops()
        raise ReachBoundary(f"pose {list(pose)}: the loops did not close")

    # ---- dynamics ----
    def model(self, pose, qd=None) -> dict:
        """M, g and (given crank rates qd, rad/s) h at `pose`, crank
        coordinates SI; Jq = dq/dx (rad per m, rad)."""
        pose = np.asarray(pose, float)
        _, Jc = self.place(pose)
        m, d = self.m, self.d
        T = np.zeros((m.nv, self.n))
        T[self.crank] = np.eye(self.n)
        Jo_inv = np.linalg.inv(Jc[:, self.other])
        T[self.other] = -Jo_inv @ Jc[:, self.crank]
        P = T[self.plate_v:self.plate_v + 6]
        R = pose_rotation(*pose[3:])
        Jx = np.vstack([P[:3], np.linalg.solve(euler_rates(*pose[3:]), R @ P[3:])])
        Jq = np.linalg.inv(Jx)
        d.qvel[:] = 0
        mujoco.mj_forward(m, d)
        Mt = np.zeros((m.nv, m.nv))
        mujoco.mj_fullM(m, d, Mt)
        g_tree = d.qfrc_bias.copy()
        out = {"M": T.T @ Mt @ T, "g": T.T @ g_tree, "h": np.zeros(self.n), "Jq": Jq}
        if qd is not None and np.any(qd):
            v = T @ np.asarray(qd, float)
            d.qvel[:] = v
            mujoco.mj_forward(m, d)
            jdv = np.zeros(3 * self.n)
            ja, jb = np.zeros((3, m.nv)), np.zeros((3, m.nv))
            for i, (a, b) in enumerate(self.tips):
                for site, J in ((a, ja), (b, jb)):
                    mujoco.mj_jacDot(m, d, J, None, d.site_xpos[site], m.site_bodyid[site])
                jdv[3 * i:3 * i + 3] = (ja - jb) @ v
            acc = np.zeros(m.nv)
            acc[self.other] = -Jo_inv @ jdv
            out["h"] = T.T @ (d.qfrc_bias - g_tree + Mt @ acc)
            d.qvel[:] = 0
        return out

    def crank_q(self, pose) -> np.ndarray | None:
        """Crank angles at a pose, each leg on its pose-0 branch (None out of reach)."""
        q, ok = self.ik.reach(pose)
        return q if ok.all() else None
