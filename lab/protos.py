"""The law of the repo with another planner on its plan/reference interface (`_planned`, `set_path`); the feedback, the shaper and the filter are untouched.
make('fast:share=0.85,...'): names and defaults in Fast.OPTS."""
import math, time
from dataclasses import replace

import numpy as np

import control.balancer as B
from control.balancer import Balancer, ControlSpec, overrides
from control.estimator import BallKF, KFSpec
from control.pointplan import PointPlan, onward, plan
from control.reference import Path


class Fast(Balancer):
    OPTS = dict(
        share=0.85,  # of the tilt's rate bound at the most the way leans (0: today's fixed jerk, plan_jerk)
        force=0.85,  # of the cap the way may lean, after what the ball's own pull takes
        pull=1.0,  # how much of the pull the estimate holds (friction, a slope) is kept free of the way
        every=0.0,  # s between new plans from where the ball is (0: only on an order)
        mix=0.3,  # of how far the ball is off the way that a new plan starts from
        hold=0.15,  # s before the way's end after which it is left alone
        path=0.0,  # share of the rate bound a path may ask: a larger one is made smaller about its centre (0: as told)
        fit=0.0,  # 1: a path is made, before the run, into the nearest motion the plate can give (pathfit.py) ...
        keep=0.0,  # ... with this much of the lean (mm/s²) kept for the ball and the feedback
        part=1.0,  # ... within this share of the tilt's speed
        off=25.0,  # mm: a ball farther off its way than this is planned for anew from where it is, at once (with every > 0)
    )

    def __init__(self, k, c, cone, spec, lag, opts):
        super().__init__(k, c, cone, spec, lag=lag)
        self.o = {**self.OPTS, **opts}
        self.took, self.last = [], -1e9

    def _bounds(self, est):
        if self.o["share"] <= 0:
            return self.spec.plan * self.a_cap, lambda peak: self.spec.plan_jerk * self.w_cap
        held = self.o["pull"] * math.hypot(*est["bias"]) if est["ok"] else 0.0
        a_max = max(self.o["force"] * self.a_cap - held, 0.3 * self.a_cap)
        return a_max, lambda peak: self.o["share"] * self.rate_at(min(peak + held, self.a_cap), 0.0)

    def _quick(self, way_of, est):
        """`way_of(a_max, j_max)` at the rate the plate has at the most that way leans."""
        a_max, jerk = self._bounds(est)
        way = way_of(a_max, jerk(0.0))
        if way is None or self.o["share"] <= 0:
            return way
        for _ in range(2):
            peak = max(math.hypot(*way.at(s)[2]) for s in np.linspace(0, way.duration, 12))
            less = way_of(a_max, jerk(peak))
            way = less or way
        return way

    def _planned(self, t, est):
        t0 = time.perf_counter()
        tau, on = t - self.way_t0, self.way or self.walked
        if on is not None and math.dist(est["pos"], on.at(tau)[0]) > B.ON_WAY_MM:
            on = None
        if on is None or on.thrown or on.target is None or not np.array_equal(on.target, self.r):
            nearer = on is not None and on is self.way and math.dist(on.at(tau)[0], self.r) < math.dist(est["pos"], self.r)
            if est["lies"] and not nearer:
                on, self.push = None, 0.0
            v = self.spec.plan_v
            now = on and B._kept_up(on.at(tau), est["pos"])
            on = on and self._quick(lambda a, j: onward(now, self.r, a, j, v), est)
            self.way = on or self._quick(lambda a, j: plan(est["pos"], est["vel"], self.r, a, j, v), est)
            self.way_t0, self.walked, self.last = t, None, t
        self.took.append(time.perf_counter() - t0)

    def _way(self, t, est):
        super()._way(t, est)
        w, o = self.way, self.o
        if o["every"] <= 0 or w is None or isinstance(w, Path) or w.thrown or t - self.last < o["every"] or est["lies"]:
            return
        tau = t - self.way_t0
        if tau > w.duration - o["hold"]:
            return
        t0 = time.perf_counter()
        self.last = t
        r, v, a = w.at(tau)
        e, ev = est["pos"] - r, est["vel"] - v
        m = 1.0 if math.hypot(*e) > o["off"] else o["mix"]
        new = self._quick(lambda am, jm: onward((r + m * e, v + m * ev, a), self.r, am, jm, self.spec.plan_v), est)
        if new is not None:
            self.way, self.way_t0 = new, t
        self.took.append(time.perf_counter() - t0)

    def set_path(self, path, t0):
        if self.o["path"] > 0:
            path = self.within(path, self.o["path"])
        if self.o["fit"] > 0:
            from pathfit import Fitted, fit
            path = Fitted.of(path, fit(path, self.limits, self.o["keep"], self.o["part"]))
        super().set_path(path, t0)

    def within(self, path, share):
        """`path` about its centre as large as `share` of the rate bound and of the cap lets it be on its fastest lap (the most of a lap, by a bisect)."""
        dt = path.lap / 360
        a = path.at(path.ramp + np.arange(361) * dt, kicked=False)[2]
        j = np.hypot(*(np.diff(a, axis=0) / dt).T)
        n = np.hypot(*a.T)[:-1]
        fits = lambda s: all(s * n <= share * self.a_cap) and all(s * x <= share * self.rate_at(min(s * y, self.a_cap), 0.0) for x, y in zip(j, n))
        if fits(1.0):
            return path
        lo, hi = 0.0, 1.0
        for _ in range(20):
            s = (lo + hi) / 2
            lo, hi = (s, hi) if fits(s) else (lo, s)
        self.scaled = lo
        return replace(path, terms=tuple((k, x * lo if k else x, y * lo if k else y) for k, x, y in path.terms))


def make(name, k, M):
    kind, _, text = name.partition(":")
    assert kind == "fast", name
    pairs = dict(p.split("=") for p in text.split(",") if p)
    mine = {n: float(v) for n, v in pairs.items() if n in Fast.OPTS}
    o = overrides(",".join(f"{n}={v}" for n, v in pairs.items() if n not in mine)) if len(mine) < len(pairs) else {}
    kf = {n: v for n, v in o.items() if n in KFSpec.__dataclass_fields__}
    ct = {n: v for n, v in o.items() if n in ControlSpec.__dataclass_fields__}
    law = Fast(k, M["c"], M["cone"], replace(ControlSpec(), **ct), M["lag"], mine)
    return law, lambda: BallKF(k, replace(KFSpec(), **kf))
