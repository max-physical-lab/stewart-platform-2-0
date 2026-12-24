"""The host's model of the machine's dynamics, in crank coordinates (MuJoCo).

    M(q)·q̈ + h(q, q̇) + g(q) = τ     (crank torques; SI: kg·m², N·m, rad)

The host plans motion within what the drives can do (host/rules/plan.py) and
needs these where the platform is. It reads them off its own copy of the
MuJoCo model (stewart XML (generated in web/assets/), the drive inertia as the cranks'
armature as plant/plant.py builds it; no ball): the tree's mass matrix
and bias forces, reduced onto the cranks through the loop closures.

The 36 weld rows (each leg's mount on its plate socket: position and
rotation, twin/mjcf.py) tie the 42 tree dofs (the plate's free joint, six
joints a leg) to the 6 cranks: Jc·v = 0. With v = T·q̇, T = [I; X] (a: the
cranks, o: the plate's free joint and the passive leg joints) and X the
exact solution of Jc_o·X = −Jc_a (Jc_o is square: LU; where it is singular,
the gimbal's Rr ∥ R3, whose yoke-fork co-spin the cranks do not drive, the
min-norm least squares by SVD),
    M = Tᵀ·M_tree·T,   g = Tᵀ·bias(q, 0),
    h = Tᵀ·(bias(q, v) − bias(q, 0) + M_tree·Ṫq̇),   Jc_o·(Ṫq̇)_o = −J̇c·v
(J̇c·v from mj_jacDot). A configuration: the plate where the pose puts it,
the cranks from the IK, the passive joints by Gauss–Newton on each loop
from the last configuration (their branch carries over; failing that, from
home: a far jump may turn the gimbal over, which M, g, h do not see; the
cranks' is the pose-0 branch by name, kin/crank.py). Jq = dq/dx
(pose in SI: m, rad) from T's plate rows: the free joint's linear velocity
is the pose's, its angular velocity (body frame) maps to the Euler rates
through R and E (kin/crank.py euler_rates).
mech/dynamics.py is another derivation (tests/test_rigid_model_match.py pins M, g, h, Jq to it: every body moved
through the IK, the yokes' and forks' own turns included).
"""

from __future__ import annotations

import copy
from collections.abc import Mapping
import functools
import json
from typing import Any
from pathlib import Path

import mujoco
import numpy as np

from core.angle import wrap
from kin.crank import CrankIK, euler_rates, pose_rotation
from host.rules.planning import (
    ReachBoundary,
)  # (the one definition: host/rules/planning.py, the planner's and the platform model's)
from host.safety.accel import V_BALANCE
from hw.params import drive
from plant.plant import ASSETS
from hw.servo import F5_RPM_MAX, MACHINE_VDC, RPM, load, rpm_cap, with_vdc

CLOSE_M = 1e-9  # loop closure, m and rad (the floor is ~1e-12: the MJCF's 12 digits vs rig JSON)
ITERS = 20  # Gauss–Newton steps from one start
RCOND = 1e-10  # Jc_o's singular values below this (relative) are its null space
SI = np.array([1e-3] * 3 + [np.pi / 180] * 3)  # pose unit -> m, rad


def _solve(A: np.ndarray, B: np.ndarray) -> np.ndarray:
    """X with A·X = B: A is square (6 weld rows for 6 joints a leg); LU (near
    the gimbal's singularity: the large co-spin rate the mechanism has), and
    where it is exactly singular the min-norm least squares (SVD)."""
    try:
        return np.linalg.solve(A, B)
    except np.linalg.LinAlgError:
        return np.linalg.lstsq(A, B, rcond=RCOND)[0]


def model_for(rig: Mapping[str, Any]) -> Dynamics:
    """A Dynamics of its own for `rig` (its own MjData: the passive joints' branch, the scratch) on this process's one compiled model of
    it: compiling is 1.4 s (felix), a copy ~ms. Every user that does not pass its own xml or rpm_max takes its model here (the planner, the
    stream filter at each stream start, a mode's, the scripts' speed rule): one owner, built once (the hub's warm-up: host/served/realbuild.py)."""
    return _compiled(json.dumps(rig, sort_keys=True)).fresh()


@functools.lru_cache(maxsize=2)
def _compiled(rig: str) -> Dynamics:
    return Dynamics(json.loads(rig))


def _bodies_only(spec: mujoco.MjSpec) -> None:
    """The spec without its meshes, their geoms and the contact pairs: M, g, h read bodies, joints,
    sites and the welds (inertias explicit: inertiafromgeom false; contacts disabled; no fluid), so
    the meshes do not enter them (not pinned by a test: a check would compile the full model). The meshes were 237 MB of a
    model the host builds twice (the planner, the stream budget), plus their compile."""
    for el in [
        *spec.pairs,
        *spec.excludes,
        *(g for g in spec.geoms if g.type == mujoco.mjtGeom.mjGEOM_MESH),
        *spec.meshes,
    ]:
        spec.delete(el)


class Dynamics:
    def __init__(self, rig: dict, xml: Path = ASSETS / "stewart.xml", rpm_max: float | None = None):
        """rpm_max: the host's motor-speed cap (RPM; default hw/servo.py rpm_cap
        at the machine's supply), what its plans keep every motor under (host/rules/plan.py)."""
        spec = mujoco.MjSpec.from_file(str(xml))
        servo, fixed = load(
            Path(xml).parent / "servo.json"
        )  # the fitted drive beside its model (a judged copy's own, #215), at the machine's supply (host/rules/plan.py)
        self.servo = with_vdc(servo, fixed, MACHINE_VDC)
        self.rpm_max = rpm_cap(self.servo, fixed) if rpm_max is None else float(rpm_max)
        if not 0 < self.rpm_max <= F5_RPM_MAX:
            raise ValueError(f"rpm_max {self.rpm_max}: the F5 speed field is 0–{F5_RPM_MAX} RPM")
        self.j0 = fixed["j0"]
        self.drive = drive(rig, self.j0)
        names = [j["name"] for j in rig["legs"][0]["joints"]]  # crank, then the passive joints
        for j in spec.joints:
            if j.name.rstrip("0123456789") == names[0]:
                j.armature = self.drive["inertia"]
        _bodies_only(spec)
        self.m = spec.compile()
        self.m.opt.disableflags |= mujoco.mjtDisableBit.mjDSBL_CONTACT  # contacts disabled: the proxies'
        #   pairs (twin/proxies.py) would only cost its mj_forward
        self.d = mujoco.MjData(self.m)
        self.ik, self.n = CrankIK(rig), len(rig["legs"])
        m, n = self.m, self.n
        dof = lambda name: m.jnt_dofadr[m.joint(name).id]
        self.crank = np.array([dof(f"{names[0]}{i}") for i in range(n)])
        passive = range(1, len(names))
        self.passive = np.array([[dof(f"{names[k]}{i}") for k in passive] for i in range(n)])
        self.passive_adr = np.array([[m.jnt_qposadr[m.joint(f"{names[k]}{i}").id] for k in passive] for i in range(n)])
        self.crank_adr = np.array([m.jnt_qposadr[m.joint(f"{names[0]}{i}").id] for i in range(n)])
        plate = m.joint("plate")
        self.plate_q, self.plate_v = plate.qposadr[0], plate.dofadr[0]
        self.other = np.array([i for i in range(m.nv) if i not in set(self.crank)])
        self.tips = [(m.site(f"tip{i}").id, m.site(f"up{i}").id) for i in range(n)]
        self.center = self.ik.center * 1e-3
        self.home = m.qpos0[self.passive_adr].copy()  # qpos0, the layout: every loop closed at pose 0

    # ---- configuration ----
    def _loops(self) -> tuple[np.ndarray, np.ndarray]:
        """(residual (6n,), Jc (6n, nv)) of the weld rows at the current qpos:
        per leg the mount site's offset from its socket, then its turn
        R_mount·R_socketᵀ as 2·sin(φ/2)·axis (its quaternion's vector part,
        w ≥ 0: zero only at φ = 0), whose rate at closure is ω_mount − ω_socket."""
        m, d = self.m, self.d
        mujoco.mj_kinematics(m, d)
        mujoco.mj_comPos(m, d)
        r, J = np.zeros(6 * self.n), np.zeros((6 * self.n, m.nv))
        pa, ra, pb, rb = (np.zeros((3, m.nv)) for _ in range(4))
        quat = np.zeros(4)
        for i, (a, b) in enumerate(self.tips):
            mujoco.mju_mat2Quat(quat, (d.site_xmat[a].reshape(3, 3) @ d.site_xmat[b].reshape(3, 3).T).ravel())
            r[6 * i : 6 * i + 3] = d.site_xpos[a] - d.site_xpos[b]
            r[6 * i + 3 : 6 * i + 6] = np.copysign(2.0, quat[0]) * quat[1:]
            mujoco.mj_jacSite(m, d, pa, ra, a)
            mujoco.mj_jacSite(m, d, pb, rb, b)
            J[6 * i : 6 * i + 3], J[6 * i + 3 : 6 * i + 6] = pa - pb, ra - rb
        return r, J

    def fresh(self) -> Dynamics:
        """Another on this one's compiled model: its own MjData (the only state a Dynamics changes: its passive joints' branch and
        scratch), the rest shared (the compiled model, the drive, the IK's reach are read only after __init__)."""
        other = copy.copy(self)
        other.d = mujoco.MjData(self.m)
        return other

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
        d.qpos[self.plate_q : self.plate_q + 7] = [*(self.center + np.asarray(pose[:3]) * 1e-3), *quat]
        for start in (d.qpos[self.passive_adr].copy(), self.home):  # far from the last pose: from home
            d.qpos[self.passive_adr] = start
            J = self._close()
            if J is not None:
                p = d.qpos[self.passive_adr]
                d.qpos[self.passive_adr] = wrap(p)  # free joints: no turns piled up
                return q, J
        d.qpos[:] = before
        self._loops()
        raise ReachBoundary(f"pose {list(pose)}: the loops did not close")

    def _close(self) -> np.ndarray | None:
        """Close every loop on its own passive joints from where they are (Jc
        there), or None: all legs in one batched Gauss–Newton step (6 rows, 5
        joints a leg; the pseudo-inverse where a leg's step is singular)."""
        d = self.d
        for _ in range(ITERS):
            r, J = self._loops()
            if np.abs(r).max() < CLOSE_M:
                return J
            A = J.reshape(self.n, 6, -1)[np.arange(self.n)[:, None], :, self.passive].transpose(0, 2, 1)
            At, rr = A.transpose(0, 2, 1), r.reshape(self.n, 6, 1)
            try:  # the normal equations (16 µs); a batched pinv is 89
                step = np.linalg.solve(At @ A, At @ rr)
            except np.linalg.LinAlgError:
                step = np.linalg.pinv(A) @ rr
            d.qpos[self.passive_adr] -= step[..., 0]
        return None

    # ---- dynamics ----
    def _rest_terms(self) -> None:
        """What mj_forward leaves in d.qM and d.qfrc_bias at the current qpos with qvel 0, without its constraint solve: the weld rows
        enter the solver only, not the mass matrix or the bias. Kinematics and centre of mass again (place() wraps the passive joints'
        turns after the loop closure), then the composite inertia with the armature (mj_makeM), the body velocities and RNE. Bit-equal
        to mj_forward on this model (the check: lane D's replay and micro-benchmarks, 2026-12-07)."""
        m, d = self.m, self.d
        mujoco.mj_kinematics(m, d)
        mujoco.mj_comPos(m, d)
        mujoco.mj_makeM(m, d)
        mujoco.mj_comVel(m, d)
        mujoco.mj_rne(m, d, 0, d.qfrc_bias)

    def model(self, pose, qd=None) -> dict:
        """M, g and (given crank rates qd, rad/s) h at `pose`, crank
        coordinates SI; Jq = dq/dx (rad per m, rad)."""
        pose = np.asarray(pose, float)
        _, Jc = self.place(pose)
        m, d = self.m, self.d
        T = np.zeros((m.nv, self.n))
        T[self.crank] = np.eye(self.n)
        Jo = Jc[:, self.other]
        T[self.other] = _solve(Jo, -Jc[:, self.crank])
        P = T[self.plate_v : self.plate_v + 6]
        R = pose_rotation(*pose[3:])
        Jx = np.vstack([P[:3], np.linalg.solve(euler_rates(*pose[3:]), R @ P[3:])])
        Jq = np.linalg.inv(Jx)
        d.qvel[:] = 0
        self._rest_terms()
        Mt = np.zeros((m.nv, m.nv))
        mujoco.mj_fullM(m, d, Mt)
        g_tree = d.qfrc_bias.copy()
        out = {"M": T.T @ Mt @ T, "g": T.T @ g_tree, "h": np.zeros(self.n), "Jq": Jq}
        if qd is not None and np.any(qd):
            v = T @ np.asarray(qd, float)
            d.qvel[:] = v
            mujoco.mj_comVel(
                m, d
            )  # (the bias at v: what mj_forward would leave, without its constraint solve: see _rest_terms)
            mujoco.mj_rne(m, d, 0, d.qfrc_bias)
            jdv = np.zeros(6 * self.n)
            pa, ra, pb, rb = (np.zeros((3, m.nv)) for _ in range(4))
            for i, (a, b) in enumerate(self.tips):
                for site, jp, jr in ((a, pa, ra), (b, pb, rb)):
                    mujoco.mj_jacDot(m, d, jp, jr, d.site_xpos[site], m.site_bodyid[site])
                jdv[6 * i : 6 * i + 3], jdv[6 * i + 3 : 6 * i + 6] = (pa - pb) @ v, (ra - rb) @ v
            acc = np.zeros(m.nv)
            acc[self.other] = _solve(Jo, -jdv)
            out["h"] = T.T @ (d.qfrc_bias - g_tree + Mt @ acc)
            d.qvel[:] = 0
        return out

    @property
    def crank_speed_max(self) -> float:
        """deg/s: the crank's speed ceiling, the motor's cap (rpm_max) through the gear: what scripts are slowed to (host/rules/scriptmath.py
        speed)."""
        return float(np.degrees(self.rpm_max * RPM / self.drive["ratio"]))

    @property
    def balance_speed_max(self) -> float:
        """deg/s: the fastest a balance's tilt may turn a crank (control/feasible.py). Asked for more, the daemon's filter would hold the plate to
        V_BALANCE and leave it behind the law; no motor of ours is slower than that."""
        return min(self.crank_speed_max, V_BALANCE)

    def stiffness(self) -> float:
        """Crank N·m/rad of a holding drive: at rest the fitted cascade
        answers a position error e (motor rad) with α = KV·KP·e, through the
        gear η·N. Proportional only: the drive's integral action (Ki) is not
        identified by the bench (docs/simulation.md), so a held load sags."""
        N = self.drive["ratio"]
        return self.drive["efficiency"] * N * N * self.j0 * self.servo["kv"] * self.servo["kp"]

    def sag(self, pose) -> np.ndarray:
        """Where gravity holds the platform off a commanded pose (pose units:
        mm, deg): each crank off by g/K, mapped through Jq."""
        m = self.model(pose)
        return np.linalg.solve(m["Jq"], -m["g"] / self.stiffness()) / SI

    def crank_many(self, poses) -> tuple[np.ndarray, np.ndarray]:
        """crank_q at every pose of poses (m, 6): (crank angles (m, legs), ok (m, legs))."""
        return self.ik.reach_many(poses)

    def crank_q(self, pose) -> np.ndarray | None:
        """Crank angles at a pose, each leg on its pose-0 branch (None out of reach)."""
        q, ok = self.ik.reach(pose)
        return q if ok.all() else None
