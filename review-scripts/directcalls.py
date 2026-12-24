"""Two checks of the law by direct call, no plate: a path set while a way is being walked (control/balancer.py _want), and how often `plan()` finds
no way from states a ball can be in.

    uv run python review-scripts/directcalls.py"""

import sys
from pathlib import Path

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

import numpy as np

from control.balancer import Balancer, ControlSpec
from control.reference import Path as RefPath
from rvbench import _plan_own, plan_fair
from wayreach import A, J, V


def path_during_a_way() -> None:
    law = Balancer(0.55, (0.0, 0.0, 60.0), 21.2, ControlSpec())
    law.shape(18.56, 4699.0)
    est = {"ok": True, "pos": np.zeros(2), "vel": np.zeros(2), "bias": np.zeros(2)}
    law.set_target((60.0, 0.0))
    law(0.0, est)
    law(0.01, est)
    law.set_reference(RefPath("circle", 20.0, 8.0, 2.0), 0.02)
    t = 0.02
    while t < 10.0:
        t += 0.01
        r = law.goal(t) if law.way is None else law.way.at(t - law.way_t0)[0]  # (what _want follows)
        est = {**est, "pos": r.copy()}
        law(t, est)
    print(f"a path set 0.01 s into a way of {law.way and round(law.way.duration, 2)} s: 10 s later the law still follows the way: {law.way is not None};"
          f" it rests at {np.round(law.way.at(t - law.way_t0)[0], 1).tolist()}, the path is at {np.round(law.goal(t), 1).tolist()}")


def no_way(n=4000) -> None:
    rng = np.random.default_rng(0)
    for name, plan in (("own", _plan_own), ("fair", plan_fair)):
        none = out = 0
        for _ in range(n):
            u = lambda r: (lambda d: d / np.hypot(*d) * r * np.sqrt(rng.uniform()))(rng.normal(size=2))
            w = plan(u(120), u(400), u(1500), u(100), A, J, V)
            none += w is None
            out += w is not None and max(np.hypot(*w.at(t)[0]) for t in np.linspace(0, w.duration, 40)) >= 125
        print(f"{name}: {n} random starts (ball within 120 mm, 400 mm/s, 1500 mm/s2; target within 100 mm): no way {none}, a way past 125 mm {out}")


if __name__ == "__main__":
    path_during_a_way()
    no_way()
