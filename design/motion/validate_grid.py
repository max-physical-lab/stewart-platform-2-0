"""Validation of the study's constraint set (docs/unify-plan/16 M5, the coordinator's check): plan_move's own min-jerk profile,
mapped onto the study's grid (s_k = u(τ_k), ṡ = u′(τ)/T, s̈ = u″(τ)/T²), must satisfy every constraint of relaxed.topp_time at every
grid point: velocity |q′|ṡ ≤ cap, and the torque |a s̈ + b ṡ² + c| ≤ tau_cap. It also checks the sampled motion's torque against the
same bound (the model's own τ, independent of the grid). Any violation is a bug in the study's formulation, not a fact about the path.

    uv run --with toppra --with ruckig python -I design/motion/validate_grid.py   (felix: sh tools/run.sh)
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402
import relaxed  # noqa: E402
from common import straight  # noqa: E402
from host.plan import min_jerk, plan_move  # noqa: E402


def mj_profile_on_grid(s: np.ndarray, T: float):
    """ṡ and s̈ of the min-jerk profile at the grid's s values: s = u(τ), so τ is found by inverting u (monotone)."""
    tau = np.zeros_like(s)
    for i, v in enumerate(s):
        lo, hi = 0.0, 1.0
        for _ in range(80):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if min_jerk(mid)[0] < v else (lo, mid)
        tau[i] = (lo + hi) / 2
    u1 = np.array([min_jerk(x)[1] for x in tau])
    u2 = np.array([min_jerk(x)[2] for x in tau])
    return u1 / T, u2 / T**2


def check(M, a, b, cap: float, pts: int = 400) -> dict:
    a, b = np.asarray(a, float), np.asarray(b, float)
    T = plan_move(M.dyn, common.RATE, a, b).T
    s, poses = straight(a, b, pts)
    q = np.array([M.dyn.crank_q(p) for p in poses])
    path_q = __import__("toppra").SplineInterpolator(s, q)
    q1, q2 = path_q(s, 1), path_q(s, 2)
    sd, sdd = mj_profile_on_grid(s, T)
    vel = np.abs(q1) * sd[:, None]  # velocity constraint per grid point, per leg
    Ms, gs, hs = [], [], []
    for k, p in enumerate(poses):
        m = M.dyn.model(p, q1[k])
        Ms.append(m["M"]), gs.append(m["g"]), hs.append(m["h"])
    Ms, gs, hs = np.array(Ms), np.array(gs), np.array(hs)
    A = np.einsum("kij,kj->ki", Ms, q1)
    B = np.einsum("kij,kj->ki", Ms, q2) + hs
    tau_grid = A * sdd[:, None] + B * (sd**2)[:, None] + gs
    lim = relaxed.tau_cap(M)
    worst_v = vel.max(axis=0)
    worst_t = np.abs(tau_grid).max(axis=0)
    viol_v = np.argwhere(vel > cap * (1 + 1e-6))
    viol_t = np.argwhere(np.abs(tau_grid) > lim * (1 + 1e-6))
    # the sampled motion (model torque from the true trajectory, independent of the grid)
    t = np.linspace(0.0, T, 2000)
    tp = np.array([a + min_jerk(x / T)[0] * (b - a) for x in t])
    qs = np.array([M.dyn.crank_q(p) for p in tp])
    qd, qdd = np.gradient(qs, t, axis=0), np.gradient(np.gradient(qs, t, axis=0), t, axis=0)
    tau_s = np.array([M.dyn.model(tp[k], qd[k])["M"] @ qdd[k] + M.dyn.model(tp[k], qd[k])["h"] + M.dyn.model(tp[k], qd[k])["g"]
                      for k in range(0, len(t), 20)])
    return {"T": T, "cap": cap, "tau_cap": lim, "grid_points": len(s),
            "peak_speed_grid": float(worst_v.max()), "peak_tau_grid": float(worst_t.max()),
            "velocity_violations": int(len(viol_v)), "torque_violations": int(len(viol_t)),
            "first_torque_violation": None if not len(viol_t) else {"grid": int(viol_t[0, 0]), "leg": int(viol_t[0, 1]),
                                                                    "tau": float(tau_grid[viol_t[0, 0], viol_t[0, 1]])},
            "sampled_peak_tau": float(np.abs(tau_s).max())}


def main() -> None:
    M = common.load_model()
    home = np.zeros(6)
    edges = dict(common.roundtrips())
    for name in ("roll+33", "y-54", "z+120", "yaw+57"):
        for cname, cap in relaxed.caps(M).items():
            r = check(M, home, edges[name], cap)
            print(name, cname, {k: (round(v, 4) if isinstance(v, float) else v) for k, v in r.items()}, flush=True)


def test_scaled_toppra_profile_meets_the_torque_cap_on_the_grid():
    """The scaled solve (relaxed.topp_time) on roll +33 at speed 1, which unscaled toppra called infeasible: its profile's torque on the
    solver's own grid is within the cap to 0.1 %, and its crank speed within the rpm cap."""
    import toppra as ta  # noqa: PLC0415
    import toppra.algorithm as algo  # noqa: PLC0415
    import toppra.constraint as tc  # noqa: PLC0415
    from topp import TorqueBand  # noqa: PLC0415
    M = common.load_model()
    e = dict(common.roundtrips())["roll+33"]
    s, poses = straight(np.zeros(6), e, 400)
    q = np.array([M.dyn.crank_q(p) for p in poses])
    path = ta.SplineInterpolator(s, q)
    q1, q2 = path(s, 1), path(s, 2)
    Ms, gs, hs = [], [], []
    for k, p in enumerate(poses):
        m = M.dyn.model(p, q1[k])
        Ms.append(m["M"]), gs.append(m["g"]), hs.append(m["h"])
    Ms, gs, hs = map(np.array, (Ms, gs, hs))
    a = np.einsum("kij,kj->ki", Ms, q1)
    b = np.einsum("kij,kj->ki", Ms, q2) + hs
    S, L, cap = relaxed.SCALE, relaxed.tau_cap(M), M.B.w_max
    inst = algo.TOPPRA([tc.JointVelocityConstraint(np.array([[-cap, cap]] * M.n)),
                        TorqueBand(S * a, S * b, S * gs, np.full((400, M.n), S * L))], path, gridpoints=s, solver_wrapper="seidel")
    traj = inst.compute_trajectory(0, 0)
    assert traj is not None
    sd = np.asarray(inst.compute_parameterization(0, 0)[1], float)
    x = sd * sd
    tau = a * (0.5 * np.gradient(x, s))[:, None] + b * x[:, None] + gs
    assert np.abs(tau).max() <= L * 1.001 and np.abs(q1 * sd[:, None]).max() <= cap * 1.001


def test_plan_move_profile_satisfies_the_study_constraints():
    """The coordinator's check, as a test: the min-jerk profile of a feasible-by-plan_move leg is inside the grid constraints."""
    M = common.load_model()
    home = np.zeros(6)
    e = np.zeros(6)
    e[2] = 120.0
    r = check(M, home, e, relaxed.caps(M)["speed1"])
    assert r["velocity_violations"] == 0 and r["torque_violations"] == 0, r


if __name__ == "__main__":
    main()
