"""B1 relaxed comparison (the coordinator's brief, M5): the 12 roundtrips (home → edge → home) under three crank speed caps,
on one relaxed model in which the budget's power ceiling and chatter are dropped, and only the acceleration share a_max
bounds the motor (torque cap a_max/per_torque, per leg). That model makes TOPP-RA a convex problem (toppra), and it is an upper
bound on the gain: it is looser than the budget (no power, no chatter). The same model is applied to min-jerk, found by
bisection on its duration: the shortest T whose sampled trajectory stays within the caps.

Caps: speed 1 = the rpm cap w_max (16.36 rad/s); vmax 250 deg/s and 60 deg/s (the M3 `vmax` regimes).
"""

from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402
from common import straight  # noqa: E402
from topp import TorqueBand  # noqa: E402

DEG = np.pi / 180
SCALES = (1.0, 1e4, 1e5, 1e3, 1e2)  # candidate scales of the torque equation for toppra (see solve_scaled)
GRID_TOL = 1.001  # the grid check's tolerance (the cap, to 0.1 %)


def caps(M) -> dict:
    return {"speed1": M.B.w_max, "vmax250": 250 * DEG, "vmax60": 60 * DEG}


def tau_cap(M) -> float:
    """The relaxed torque cap, N·m: the acceleration share alone (per_torque·|τ| ≤ a_max)."""
    return M.B.a_max / M.B.per_torque


def minjerk_ok(M, a, b, T: float, cap: float, n: int = 240) -> bool:
    from host.plan import min_jerk  # noqa: PLC0415
    a, b = np.asarray(a, float), np.asarray(b, float)
    t = np.linspace(0.0, T, n)
    poses = np.array([a + min_jerk(x / T)[0] * (b - a) for x in t])
    q = np.array([M.dyn.crank_q(p) for p in poses])
    if any(v is None for v in q):
        return False
    qd = np.gradient(q, t, axis=0)
    qdd = np.gradient(qd, t, axis=0)
    if np.abs(qd).max() > cap:
        return False
    for k in range(n):
        m = M.dyn.model(poses[k], qd[k])
        if np.abs(m["M"] @ qdd[k] + m["h"] + m["g"]).max() > tau_cap(M):
            return False
    return True


def minjerk_time(M, a, b, cap: float) -> float:
    """The shortest min-jerk duration under the relaxed caps (bisection; the speed bound gives the lower end)."""
    lo, hi = 1e-3, 1.0
    while not minjerk_ok(M, a, b, hi, cap):
        hi *= 2
        if hi > 60:
            return float("inf")
    for _ in range(22):
        mid = (lo + hi) / 2
        lo, hi = (lo, mid) if minjerk_ok(M, a, b, mid, cap) else (mid, hi)
    return hi


def interval_torque(a_c, b_c, gs, s, x) -> float:
    """The largest |τ| the grid's profile implies, checked on each interval, not on the grid's central differences: on an
    interval the acceleration is u_i = (x_{i+1} − x_i)/(2Δs_i), and τ at both of its ends uses that u_i. The central estimate
    averages the two intervals at a grid point and misses a switch (the blended spline: 1.20·cap central; the interval peak
    is what toppra enforces)."""
    u = (x[1:] - x[:-1]) / (2 * np.diff(s))  # (n−1,), per interval
    worst = 0.0
    for k in (slice(None, -1), slice(1, None)):  # the interval's left end, then its right end
        tau = a_c[k] * u[:, None] + b_c[k] * x[k][:, None] + gs[k]
        worst = max(worst, float(np.abs(tau).max()))
    return worst


def solve_scaled(M, path, s, a_c, b_c, gs, cap: float):
    """TOPP-RA on a path with the relaxed caps, returning (duration, scale, sd): the first candidate scale of the torque equation
    whose profile meets the torque cap and the speed cap on the grid, checked on the solver's own quantities. toppra's seidel
    solver is ill-conditioned here and its feasibility depends on that scale (z −19: infeasible at 1000, feasible at 1 and 10⁴;
    roll +33: the reverse), so no single scale is trusted. (inf, None, None) when no candidate is feasible."""
    import toppra.algorithm as algo  # noqa: PLC0415
    import toppra.constraint as tc  # noqa: PLC0415
    pts = len(s)
    q1 = path(s, 1)
    for S in SCALES:
        # toppra enforces the torque at its grid points with its own acceleration estimate; the interval peak (interval_torque)
        # can exceed the cap by the discretization error. Then the cap is tightened by the measured overshoot and re-solved, so the
        # accepted profile is feasible on the intervals (a slower, honest bound, not a relaxed one).
        f = 1.0
        for _ in range(8):
            inst = algo.TOPPRA([tc.JointVelocityConstraint(np.array([[-cap, cap]] * M.n)),
                                TorqueBand(S * a_c, S * b_c, S * gs, S * np.full((pts, M.n), tau_cap(M) / f))], path, gridpoints=s,
                               solver_wrapper="seidel")
            traj = inst.compute_trajectory(0, 0)
            if traj is None:
                break
            sd = np.asarray(inst.compute_parameterization(0, 0)[1], float)
            if np.abs(q1 * sd[:, None]).max() > cap * GRID_TOL:
                break
            peak = interval_torque(a_c, b_c, gs, s, sd * sd)
            if peak <= tau_cap(M) * GRID_TOL:
                return float(traj.duration), S, sd
            f *= peak / tau_cap(M) * 1.0005
    return float("inf"), None, None


def path_terms(M, poses, path, s):
    """Torque terms along a path, τ = a·ṡ² + b·ṡ̇… in the canonical form: a = M q′, b = M q″ + h, c = g, one row per grid point."""
    q1, q2 = path(s, 1), path(s, 2)
    Ms, gs, hs = [], [], []
    for k, p in enumerate(poses):
        m = M.dyn.model(p, q1[k])
        Ms.append(m["M"]), gs.append(m["g"]), hs.append(m["h"])
    Ms, gs, hs = np.array(Ms), np.array(gs), np.array(hs)
    return np.einsum("kij,kj->ki", Ms, q1), np.einsum("kij,kj->ki", Ms, q2) + hs, gs


def topp_time(M, a, b, cap: float, pts: int = 400) -> float:
    """TOPP-RA (toppra) on the same relaxed caps: velocity |q̇| ≤ cap, constant torque cap; time-optimal rest to rest."""
    import toppra as ta  # noqa: PLC0415
    s, poses = straight(a, b, pts)
    q = np.array([M.dyn.crank_q(p) for p in poses])
    if any(v is None for v in q):
        return float("inf")
    path = ta.SplineInterpolator(s, q)
    a_c, b_c, gs = path_terms(M, poses, path, s)
    return solve_scaled(M, path, s, a_c, b_c, gs, cap)[0]


def main() -> None:
    import json  # noqa: PLC0415
    M = common.load_model()
    home = np.zeros(6)
    out = {"tau_cap": tau_cap(M), "caps_rad_s": caps(M), "roundtrips": {}}
    for name, e in common.roundtrips():
        row = {}
        for cname, cap in caps(M).items():
            mo = minjerk_time(M, home, e, cap) + minjerk_time(M, e, home, cap)
            to = topp_time(M, home, e, cap) + topp_time(M, e, home, cap)
            row[cname] = {"minjerk_s": mo, "topp_s": to, "gain": 1 - to / mo if np.isfinite(mo) and np.isfinite(to) else None}
        out["roundtrips"][name] = row
        print(name, {k: (round(v["gain"], 3) if v["gain"] is not None else None) for k, v in row.items()}, flush=True)
    gains = {c: [r[c]["gain"] for r in out["roundtrips"].values() if r[c]["gain"] is not None] for c in caps(M)}
    out["median_gain"] = {c: float(np.median(g)) if g else None for c, g in gains.items()}
    out["n_ok"] = {c: len(g) for c, g in gains.items()}
    print("median gain", out["median_gain"], "n", out["n_ok"], flush=True)
    (Path(__file__).resolve().parent / "out").mkdir(exist_ok=True)
    (Path(__file__).resolve().parent / "out" / "relaxed_bound.json").write_text(json.dumps(out, indent=1, default=float))


if __name__ == "__main__":
    main()
