"""One rally of the bench with every plan call probed per flight time (docs/rally.md §4.10: the orbit switch).

    sh tools/lane.sh -m 1.35 1 uv run python -m rally.probe 2008 14 [k=v …] [--planner tick]

Per plan call (host/returner.py `_plan`: every 30 ms of a flight, the last one before the commit): the strike
chosen (tf, u, contact, usage ratios) and, with the planner held to each flight time in turn, the best feasible
candidate at that tf (σ_L, u, usage) or the limit that stopped it. The pickle (design/out/rally/probe_<seed>.pkl) is
read by `--report`: the decisions per strike (the last plan before its commit).
"""

from __future__ import annotations

import argparse
import pickle
from dataclasses import replace

import numpy as np

from balance.wall import Wall
from host.rallier import RSPEC

from . import draw, trial
from .bench import AZ, D, H, OUT
from .orbit import Setup
from .plan import RallyPlanner


def _patch(log: list) -> None:
    orig, busy = RallyPlanner.plan, [False]

    def plan(self, t_in, start, t_e, p, v):
        out = orig(self, t_in, start, t_e, p, v)
        if busy[0]:
            return out
        busy[0] = True
        try:
            s, info = out
            rec = {"t_in": t_in, "t_e": t_e, "tf": None if s is None else s.tf, "u": None if s is None else s.u,
                   "tc": None if s is None else s.t_c, "sigma": None if s is None else s.sigma_L,
                   "use": None if s is None else s.use, "binding": info.get("binding"), "probe": []}
            keep = self.tfs
            for tf in keep:
                self.tfs = np.array([tf])
                q, qi = orig(self, t_in, start, t_e, p, v)
                rec["probe"].append((float(tf), None if q is None else (q.sigma_L, q.u, q.t_c, q.use), qi.get("binding")))
            self.tfs = keep
        finally:
            busy[0] = False
        log.append(rec)
        return out

    RallyPlanner.plan = plan  # pyright: ignore[reportAttributeAccessIssue]


def record(seed: int, hits: int, planner: str, kv: list[str]) -> str:
    spec, over = {}, {}
    for it in kv:
        k, v = it.split("=", 1)
        (over if k in draw.OVER else spec)[k] = float(v)
    log: list = []
    _patch(log)
    wall = Wall(distance=D, azimuth=AZ)
    truth, cam, level, tw, serve = draw.ball_camera(seed, {}, wall)
    tw, world = draw.machine(seed, {}, tw, True)
    cam, tw, world = draw.over(seed, over, cam, tw, world, wall)
    st = Setup(wall, H)
    p, runner, rally = trial.setup(st, truth=truth, wall=tw, camera=cam, spec=replace(RSPEC, **spec), seed=seed,
                                   level=level, planner=planner, world=world)
    out, _ = trial._run(p, runner, rally, st, tw, serve, hits, 30 + trial.PER_HIT * hits, False, False)
    path = OUT / f"probe_{seed}.pkl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "wb") as fh:
        pickle.dump({"log": log, "out": out, "t0": p.t - out["t"], "seed": seed}, fh)
    print(seed, out["hits"], out["end"], len(log), "plan calls", flush=True)
    return str(path)


def report(path: str) -> None:
    """Per strike (a contact time) the last plan made for it: the chosen tf, u, usage and each tf's best."""
    with open(path, "rb") as fh:
        d = pickle.load(fh)
    last: dict = {}
    for r in d["log"]:  # (a strike's plans: contacts within 0.3 s of each other; the last is the one in force)
        if r["tc"] is not None:
            key = next((k for k in last if abs(k - r["tc"]) < 0.3), r["tc"])
            last.pop(key, None)
            last[r["tc"]] = r
    for i, (tc, r) in enumerate(sorted(last.items())):
        use = r["use"]
        row = " ".join("  -- " if q is None else f"{q[0]:3.0f}/{q[1]:3.0f}/{max(q[3]['rate'], q[3]['accel']):.2f}"
                       for _, q, _ in r["probe"])
        print(f"{i:3d} tc {tc - d['t0']:7.3f} tf {r['tf']:.3f} u {r['u']:4.0f} rate {use['rate']:.2f} acc {use['accel']:.2f} "
              f"time {use['time']:.2f} | per tf σ/u/load: {row}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("seed", nargs="?", type=int)
    ap.add_argument("hits", nargs="?", type=int, default=14)
    ap.add_argument("kv", nargs="*")
    ap.add_argument("--planner", default="tick")
    ap.add_argument("--report")
    a = ap.parse_args()
    report(a.report or record(a.seed, a.hits, a.planner, a.kv))


if __name__ == "__main__":
    main()
