"""B1 (docs/unify-plan/16 M5): plan_move (min-jerk, host/plan.py) vs TOPP-RA (topp.py) on the same straight pose paths: the C2
roundtrips (home → edge → home, each leg a straight line) and the 14-waypoint tilt sequence (stops at each waypoint, and blended).
Every motion is measured the same way (common.sample_metrics). Run on felix: sh tools/run.sh (see README)."""

from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402
import topp  # noqa: E402
from common import DT, sample_metrics, straight  # noqa: E402
from host.plan import plan_move, plan_path  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"


def minjerk_metrics(M, a, b) -> dict:
    plan = plan_move(M.dyn, common.RATE, a, b)
    t = np.arange(0.0, plan.T + DT / 2, DT)
    poses = np.array([plan(x) for x in t])
    q = np.array([M.dyn.crank_q(p) for p in poses])
    qd = np.gradient(q, DT, axis=0)
    qdd = np.gradient(qd, DT, axis=0)
    return sample_metrics(M, poses, q, qd, qdd) | {"planner_T": plan.T, "binding": plan.binding}


def minjerk_speed(T: float, s: np.ndarray) -> np.ndarray:
    """ṡ(s) of the min-jerk move of duration T (its path parameter s = u(τ), ṡ = u′(τ)/T): a feasible start for TOPP-RA."""
    from host.plan import min_jerk
    tau = np.zeros_like(s)
    for i, v in enumerate(s):  # u is monotone on [0,1]: bisection
        lo, hi = 0.0, 1.0
        for _ in range(60):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if min_jerk(mid)[0] < v else (lo, mid)
        tau[i] = (lo + hi) / 2
    return np.array([min_jerk(x)[1] for x in tau]) / T


def topp_metrics(M, a, b) -> dict:
    a, b = np.asarray(a, float), np.asarray(b, float)
    s = np.linspace(0.0, 1.0, 301)
    T0 = plan_move(M.dyn, common.RATE, a, b).T
    traj, sd, path, info = topp.solve(M, lambda x: a + x * (b - a), s, sd0=0.5 * minjerk_speed(T0, s))  # a strictly feasible start: toppra's collocation breaks a binding one
    if traj is None:
        return {"infeasible": True}
    t, s_of_t, q, qd, qdd = topp.sample(traj, sd, s, DT)
    poses = a + s_of_t[:, None] * (b - a)
    return sample_metrics(M, poses, q, qd, qdd) | {"solver_T": float(traj.duration)}


def main() -> None:
    M = common.load_model()
    res = {"stale_spread": common.STALE_SPREAD, "rate": common.RATE, "w_max": M.B.w_max, "motions": {}}
    home = np.zeros(6)
    for name, e in common.roundtrips():
        for leg, (a, b) in (("out", (home, e)), ("back", (e, home))):
            t0 = time.time()
            mj = minjerk_metrics(M, a, b)
            tp = topp_metrics(M, a, b)
            res["motions"][f"{name}:{leg}"] = {"minjerk": mj, "topp": tp, "wall_s": round(time.time() - t0, 1)}
            print(name, leg, "minjerk T", round(mj["duration_s"], 3), "topp T", round(tp.get("duration_s", -1), 3),
                  "shares", round(mj["torque_share"], 3), round(tp.get("torque_share", -1), 3), flush=True)
    OUT.mkdir(exist_ok=True)
    (OUT / "b1_roundtrips.json").write_text(json.dumps(res, indent=1, default=float))


if __name__ == "__main__":
    main()
