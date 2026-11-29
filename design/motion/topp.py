"""TOPP-RA (Pham & Pham, T-RO 2018; toppra 0.6.x) on the study's model: the time-optimal speed profile along a pose path,
under the same budget plan_move uses, mapped to toppra's canonical linear constraints.

With the path in crank space q(s) (a spline of crank_q along the pose path), x = ṡ², u = s̈:
    τ = M q̈ + h(q, q̇) + g = (M q′) u + (M q″ + h(q, q′)) x + g        (h quadratic in q̇, so h(q̇) = x·h(q′))
and the budget (host/plan.py) bounds the motor acceleration per leg, per_torque·|τ| + chatter·|q̇| ≤ min(a_max, p_max/(N|q̇|)).
The speed-dependent ceiling and chatter are not linear in x: they enter as a per-grid torque limit, taken at the crank rates
of the previous pass (three passes; the last solution is what is measured). The crank speed cap is a velocity constraint.
"""

from __future__ import annotations

import numpy as np
import toppra as ta
import toppra.algorithm as algo
import toppra.constraint as tc
from toppra.constraint import LinearConstraint

from common import Model


class TorqueBand(LinearConstraint):
    """Canonical linear form a·u + b·x + c = τ with |τ_i| ≤ lim_i per grid point (toppra's LinearConstraint contract)."""

    def __init__(self, a, b, c, lim):
        super().__init__()
        self.a, self.b, self.c, self.lim = a, b, c, lim
        self.identical = False

    def compute_constraint_params(self, path, gridpoints, *args, **kwargs):
        N1, n = self.a.shape
        F = np.zeros((N1, 2 * n, n))
        F[:, :n, :] = np.eye(n)
        F[:, n:, :] = -np.eye(n)
        g = np.concatenate([self.lim, self.lim], axis=1)
        return self.a, self.b, self.c, F, g, None, None


def solve(M: Model, pose_of, s_grid: np.ndarray, passes: int = 3, sd0: np.ndarray | None = None):
    """TOPP-RA over the pose path pose_of(s) (s ∈ [0,1], on s_grid). Returns (traj, sd(s) on s_grid, the path, the solve info).
    sd0: the first pass's ṡ(s) (default: the crank cap, which is infeasible: the chatter term grows with speed, so the
    refinement starts from a feasible profile, e.g. min-jerk's, see b1.py)."""
    B = M.B
    poses = np.array([pose_of(s) for s in s_grid])
    q = []
    for p in poses:
        qq = M.dyn.crank_q(p)
        if qq is None:
            raise ValueError(f"the path leaves the workspace at {np.round(p, 2).tolist()}")
        q.append(qq)
    path = ta.SplineInterpolator(s_grid, np.array(q))
    q1, q2 = path(s_grid, 1), path(s_grid, 2)
    # per grid: the model at the pose, crank rates of unit ṡ (h quadratic: h(q̇) = x·h(q′))
    Ms, gs, hs = [], [], []
    for k, p in enumerate(poses):
        m = M.dyn.model(p, q1[k])
        Ms.append(m["M"]), gs.append(m["g"]), hs.append(m["h"])
    Ms, gs, hs = np.array(Ms), np.array(gs), np.array(hs)
    a = np.einsum("kij,kj->ki", Ms, q1)
    b = np.einsum("kij,kj->ki", Ms, q2) + hs
    c = gs
    # the crank speed at which the chatter alone takes the whole drive ceiling: above it no torque is left, so the speed
    # cap is the smaller of the rpm cap and this (chatter·v = min(a_max, p_max/(N·v)) → v* = min(a_max/chatter, √(p_max/(N·chatter)))).
    v_star = min(B.a_max / B.chatter, np.sqrt(B.p_max / (B.ratio * B.chatter)))
    cap = min(B.w_max, v_star)
    vlim = np.array([[-cap, cap]] * M.n)
    sd = np.full(len(s_grid), B.w_max / max(np.abs(q1).max(), 1e-9)) if sd0 is None else np.asarray(sd0, float)
    info = {"passes": []}
    best = None
    sd_hi = sd.copy()  # the running maximum of the speeds seen: the limits use it, so they only tighten (a conservative fixed point)
    for it in range(passes):
        sd_hi = np.maximum(sd_hi, sd)
        qd = np.abs(q1) * sd_hi[:, None]
        lim = np.maximum(M.ceiling(qd) - B.chatter * np.abs(qd), 0.0) / B.per_torque  # the budget at the fastest speeds so far
        # toppra's collocation between grid points can need a little room the grid does not show: the limit is tightened by the
        # smallest factor that solves; the factor is kept (and the exact check below decides what is accepted)
        traj = None
        for factor in (1.0, 0.99, 0.97, 0.94, 0.9, 0.8):
            inst = algo.TOPPRA([tc.JointVelocityConstraint(vlim), TorqueBand(a, b, c, lim * factor)], path,
                               gridpoints=s_grid, solver_wrapper="seidel")
            traj = inst.compute_trajectory(0, 0)
            if traj is not None:
                break
        if traj is None:
            info["passes"].append({"it": it, "infeasible": True})
            break
        sd_new = np.asarray(inst.compute_parameterization(0, 0)[1], float)  # (us, ṡ on the grid, xs)
        share = exact_share(M, a, b, c, q1, s_grid, sd_new)
        info["passes"].append({"it": it, "duration": float(traj.duration), "limit_factor": factor, "exact_share": share})
        if share <= 1.0005:
            best = (traj, sd_new)
        sd = sd_new
    if best is None:
        return None, None, path, info
    traj, sd = best
    info["sd"] = sd
    return traj, sd, path, info


def exact_share(M: Model, a, b, c, q1, s_grid, sd) -> float:
    """The budget's own check on a profile: the motor acceleration per_torque·|τ| + chatter·|q̇| over the ceiling, at the grid."""
    B = M.B
    x = sd * sd
    sdd = 0.5 * np.gradient(x, s_grid)
    tau = a * sdd[:, None] + b * x[:, None] + c
    qd = np.abs(q1) * sd[:, None]
    return float(((B.per_torque * np.abs(tau) + B.chatter * qd) / M.ceiling(qd)).max())


def sample(traj, sd: np.ndarray, s_grid: np.ndarray, dt: float):
    """The solved motion sampled every dt: times, path parameter s(t), crank q, q̇, q̈ (K,n)."""
    T = float(traj.duration)
    ds = np.diff(s_grid)
    tk = np.concatenate([[0.0], np.cumsum(ds / np.maximum(0.5 * (sd[1:] + sd[:-1]), 1e-9))])  # t(s) by the trapezoid
    t = np.arange(0.0, T + dt / 2, dt)
    s_of_t = np.interp(t, tk, s_grid)
    return t, s_of_t, traj(t), traj(t, 1), traj(t, 2)
