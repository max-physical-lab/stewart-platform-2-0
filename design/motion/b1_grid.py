"""B1 with the exact-budget grid solver (grid.py) on the same motions as b1.py. Each motion: plan_move (min-jerk) and the
time-optimal profile, measured by common.sample_metrics on the same budget."""
from __future__ import annotations

import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402
import grid  # noqa: E402
from common import DT, sample_metrics  # noqa: E402
from host.plan import plan_move  # noqa: E402


def mj(M, a, b) -> dict:
    plan = plan_move(M.dyn, common.RATE, a, b)
    t = np.arange(0.0, plan.T + DT / 2, DT)
    poses = np.array([plan(x) for x in t])
    q = np.array([M.dyn.crank_q(p) for p in poses])
    qd = np.gradient(q, DT, axis=0)
    qdd = np.gradient(qd, DT, axis=0)
    return sample_metrics(M, poses, q, qd, qdd) | {"planner_T": float(plan.T)}


def to(M, a, b, n: int = 401) -> dict:
    a, b = np.asarray(a, float), np.asarray(b, float)
    s = np.linspace(0.0, 1.0, n)
    r = grid.run(M, lambda x: a + x * (b - a), s, DT)
    return sample_metrics(M, r["poses"], r["q"], r["qd"], r["qdd"]) | {"solver_T": r["T"], "cap": r["cap"]}


if __name__ == "__main__":
    M = common.load_model()
    home = np.zeros(6)
    e = np.zeros(6)
    e[2] = 120.0
    print("minjerk", {k: round(float(v), 3) for k, v in mj(M, home, e).items() if isinstance(v, (float, np.floating))})
    print("grid   ", {k: round(float(v), 3) for k, v in to(M, home, e).items()})
