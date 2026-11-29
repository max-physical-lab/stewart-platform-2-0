"""B1 baseline (docs/unify-plan/16 M5): the min-jerk planner (host/plan.py plan_move, plan_path with a stop at each waypoint) on
the C2 motion set: 12 roundtrips = 24 legs (home → edge → home), and the 14-waypoint tilt sequence. Every motion measured by
common.sample_metrics on the same budget. Writes design/motion/out/b1_minjerk.json."""

from __future__ import annotations

import json
import sys
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parent))
import common  # noqa: E402
from common import DT, sample_metrics  # noqa: E402
from host.plan import plan_move, plan_path  # noqa: E402

OUT = Path(__file__).resolve().parent / "out"


def sample_plan(M, plan) -> dict:
    """Metrics of a Plan or a Path (both callable on t, with .T): poses, then crank q and its derivatives by finite differences."""
    t = np.arange(0.0, plan.T + DT / 2, DT)
    poses = np.array([plan(x) for x in t])
    q = np.array([M.dyn.crank_q(p) for p in poses])
    qd = np.gradient(q, DT, axis=0)
    qdd = np.gradient(qd, DT, axis=0)
    return sample_metrics(M, poses, q, qd, qdd) | {"T": float(plan.T)}


def main() -> None:
    M = common.load_model()
    home = np.zeros(6)
    res = {"stale_spread": common.STALE_SPREAD, "rate": common.RATE, "w_max": M.B.w_max, "legs": {}, "sequence": {}}
    for name, e in common.roundtrips():
        for leg, (a, b) in (("out", (home, e)), ("back", (e, home))):
            res["legs"][f"{name}:{leg}"] = sample_plan(M, plan_move(M.dyn, common.RATE, a, b))
    pts = common.tilt_waypoints()
    plan = plan_path(M.dyn, common.RATE, [p for _, p in pts])
    res["sequence"] = {"waypoints": len(pts), "stops": True} | sample_plan(M, plan)
    OUT.mkdir(exist_ok=True)
    (OUT / "b1_minjerk.json").write_text(json.dumps(res, indent=1, default=float))
    worst = max(res["legs"].values(), key=lambda r: r["torque_share"])
    print("legs", len(res["legs"]), "sum T", round(sum(r["T"] for r in res["legs"].values()), 3),
          "worst share", round(worst["torque_share"], 3), "sequence T", round(res["sequence"]["T"], 3), flush=True)


if __name__ == "__main__":
    main()
