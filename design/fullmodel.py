"""Full-model metrics of a design over the poses it reaches (design/fullmodel.mjs,
ported onto mech/dynamics.py): worst-direction stiffness of K = k·JqᵀJq,
acceleration and velocity capability, gravity load, resolution, natural
frequency, drive inertia share. Units: N/mm, N·m/deg, m/s², rad/s², m/s,
rad/s, µm, deg. The arithmetic is the JS's (power iteration for the largest
eigenvalue, inverse of JqᵀJq·k): tests/test_fullmodel.py pins it to node.
"""

from __future__ import annotations

import math

import numpy as np

from balance.servo import RPM_MAX
from mech.dynamics import H, SI, Dynamics, ReachBoundary
from mech.model import mech_model
from space.kin import DEG, compose, pose_T
from space.platform import Platform

from .method.poses import HALF, reach_poses, task_poses

COUNTS = 16384  # encoder counts per motor turn
WORSE = {"gravity": max, "resT": max, "resR": max, "inertia": max}  # others: min is worst
__all__ = ["HALF", "reach_poses", "task_poses", "crank_stiffness", "stiffness_each", "stiffness", "full_model"]


def max_eig(A) -> float:
    """Largest eigenvalue of a symmetric positive (semi)definite matrix (JS: 300 power steps)."""
    A = np.asarray(A, float)
    v = 1 + 0.1 * np.arange(len(A))
    for _ in range(300):
        w = A @ v
        v = w / math.hypot(*w)
    return float((A @ v) @ v)


def stiff_at(Jq, k: float) -> dict:
    """Worst-direction translational (N/mm) and rotational (N·m/deg) stiffness of
    K = k·JqᵀJq: 1/σ_max of the compliance blocks of C = K⁻¹."""
    Jq = np.asarray(Jq, float)
    C = np.linalg.inv(Jq.T @ Jq * k)
    return {"stiffT": 1 / max_eig(C[:3, :3]) * 1e-3, "stiffR": 1 / max_eig(C[3:, 3:]) * DEG}


def crank_stiffness(mech, servo: dict) -> float:
    """Crank-side servo stiffness (N·m/rad)."""
    return servo["kp"] * servo["kv"] * mech.rotor_inertia * mech.ratio ** 2 * mech.efficiency


def _crank_jacobian(P: Platform, pose) -> np.ndarray:
    """dq/dx at pose by central differences (mech.dynamics's, without the bodies)."""
    pose = np.asarray(pose, float)
    d = np.diag(H)
    Tp = pose_T(np.concatenate([pose + d, pose - d]), P.center)
    Tm = compose((Tp[0][:, None], Tp[1][:, None]), (P.mounts[0][None], P.mounts[1][None]))
    r = P.legs.solve(Tm, P.last_q(), P.branches)
    if not r["ok"].all():
        raise ReachBoundary(f"a leg cannot close next to pose {list(pose)}")
    q = r["q"][:, :, 0]
    return ((q[:6] - q[6:]) / (2 * H * SI)[:, None]).T


def stiffness_each(rig: dict, poses, k: float, P: Platform | None = None) -> list:
    """Stiffness alone (IK only, no masses) at each pose, solved from home (so a
    pose's value does not depend on the others); None where the pose does not
    solve or its Jacobian probes cross the reach edge."""
    P = P or Platform(rig)
    out = []
    for pose in poses:
        P.reset()
        if not P.solve(pose).ok:
            out.append(None)
            continue
        try:
            out.append(stiff_at(_crank_jacobian(P, pose), k))
        except ReachBoundary:
            out.append(None)
    return out


def stiffness(rig: dict, poses, k: float, P: Platform | None = None) -> dict | None:
    """Worst over the poses (the min of stiffness_each)."""
    each = [s for s in stiffness_each(rig, poses, k, P) if s]
    return {"stiffT": min(s["stiffT"] for s in each), "stiffR": min(s["stiffR"] for s in each),
            "poses": len(each), "of": len(poses)} if each else None


def _at_pose(dyn: Dynamics, pose, k, tau_lim, w_lim, dq, D) -> dict:
    m = dyn.model(pose)
    M, g, Jq = m["M"], m["g"], m["Jq"]
    MJ = M @ Jq

    def ball(rows, k0, lim):
        return min(lim(i) / math.hypot(*r[k0:k0 + 3]) for i, r in enumerate(rows))
    Jx = np.linalg.inv(Jq)

    def step(k0, unit):
        return max(math.hypot(*Jx[k0:k0 + 3, i]) for i in range(6)) * dq * unit
    return {**stiff_at(Jq, k),
            "accT": ball(MJ, 0, lambda i: tau_lim - abs(g[i])), "accR": ball(MJ, 3, lambda i: tau_lim - abs(g[i])),
            "velT": ball(Jq, 0, lambda _i: w_lim), "velR": ball(Jq, 3, lambda _i: w_lim),
            "gravity": max(abs(x) for x in g) / tau_lim, "resT": step(0, 1e6), "resR": step(3, 1 / DEG),
            "natural": math.sqrt(k / max_eig(M)) / (2 * math.pi), "inertia": max_eig(M - D * np.eye(len(M))) / D}


def full_model(meshes: dict, catalog: dict, rig: dict, servo: dict, poses=None, rpm: float = RPM_MAX) -> dict | None:
    """Worst case over the poses a design reaches; meshes and catalog match rig
    (variant plate included); servo: servo.json params; rpm: the motor-speed cap
    (balance/servo.py RPM_MAX; the frozen JS's was 1500)."""
    if poses is None:
        from .coverage import directions  # noqa: PLC0415
        poses = task_poses(directions())
    mech = mech_model(meshes, catalog, rig)
    P = Platform(rig)
    dyn, N = Dynamics(P, mech), mech.ratio
    tau_motor = mech.rotor_inertia * servo["amax"]  # the measured low-speed torque ceiling
    k = crank_stiffness(mech, servo)
    tau_lim, w_lim = mech.efficiency * N * tau_motor, rpm * 2 * math.pi / 60 / N
    rows, home = [], None
    for pose in poses:
        P.reset()
        if not P.solve(pose).ok:
            continue
        try:
            rows.append(_at_pose(dyn, pose, k, tau_lim, w_lim, 2 * math.pi / (COUNTS * N), mech.drive_inertia))
            if all(v == 0 for v in pose):
                home = rows[-1]
        except ReachBoundary:  # the differences cross the reach edge
            pass
    if not rows:
        return None
    worst = {key: WORSE.get(key, min)(r[key] for r in rows) for key in rows[0]}
    return {**worst, "home": home, "poses": len(rows), "of": len(poses), "plateMass": mech.platform.m,
            "crankStiffness": k, "tauLim": tau_lim, "servoLimitHz": math.sqrt(k / mech.drive_inertia) / (2 * math.pi)}
