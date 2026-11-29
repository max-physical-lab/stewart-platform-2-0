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
from common import DT, straight  # noqa: E402
from topp import TorqueBand  # noqa: E402

DEG = np.pi / 180
SCALE = 1000.0  # the torque equation's scale for toppra (see topp_time)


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


def topp_time(M, a, b, cap: float, pts: int = 400) -> float:
    """TOPP-RA (toppra) on the same relaxed caps: velocity |q̇| ≤ cap, constant torque cap; time-optimal rest to rest."""
    import toppra as ta  # noqa: PLC0415
    import toppra.algorithm as algo  # noqa: PLC0415
    import toppra.constraint as tc  # noqa: PLC0415
    s, poses = straight(a, b, pts)
    q = np.array([M.dyn.crank_q(p) for p in poses])
    if any(v is None for v in q):
        return float("inf")
    path = ta.SplineInterpolator(s, q)
    q1, q2 = path(s, 1), path(s, 2)
    Ms, gs, hs = [], [], []
    for k, p in enumerate(poses):
        m = M.dyn.model(p, q1[k])
        Ms.append(m["M"]), gs.append(m["g"]), hs.append(m["h"])
    Ms, gs, hs = np.array(Ms), np.array(gs), np.array(hs)
    a_c = np.einsum("kij,kj->ki", Ms, q1)
    b_c = np.einsum("kij,kj->ki", Ms, q2) + hs
    lim = np.full((pts, M.n), tau_cap(M))
    # toppra's seidel solver is ill-conditioned on this equation (a ~ 1e-3, c ~ 0.3): unscaled, feasible problems come back
    # infeasible (roll +33: feasibility not monotone in the limit). Scaling the whole equation by SCALE fixes it; the profile
    # is checked on the grid against the unscaled cap (validate_grid.py), to 0.1 %.
    inst = algo.TOPPRA([tc.JointVelocityConstraint(np.array([[-cap, cap]] * M.n)), TorqueBand(SCALE * a_c, SCALE * b_c, SCALE * gs, SCALE * lim)], path,
                       gridpoints=s, solver_wrapper="seidel")
    traj = inst.compute_trajectory(0, 0)
    return float("inf") if traj is None else float(traj.duration)


def main() -> None:
    import json  # noqa: PLC0415
    M = common.load_model()
    home = np.zeros(6)
    out = {"tau_cap": tau_cap(M), "caps_rad_s": caps(M), "roundtrips": {}}
    for name, e in common.roundtrips():
        if not name.startswith(("z+120", "roll+33", "pitch+38", "yaw+57", "x+62", "y+68")):  # the positive edge of each axis first
            pass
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
