"""Version 7: `conf` without a word in the filter: the law itself sees from the estimate that the ball lies (or swings about one place), and leaves it there or leans slowly."""
import math
from collections import deque
from dataclasses import dataclass, replace
import numpy as np
from control.balancer import Balancer, _clip, gains
from control.reference import Path
from conf import hop
from gov import _Slow

EVERY = 0.01  # s


@dataclass(frozen=True)
class CalmSpec:
    stay: float = 0.25  # s: a ball that stays this long
    within: float = 4.0  # mm: within this of one place lies there
    out: float = 1.5  # mm: until it is this far from it
    sw: float = 1.0  # and this share of its swing
    outs: float = 0.0  # mm: the same for a ball left near its target
    look: float = 0.3  # s: the lean it is left at is the mean of these
    near: float = 8.0
    near2: float = 8.0
    keep: float = 2.0
    ramp: float = 1000.0
    over: float = 6.0
    late: float = 0.12
    e0: float = 15.0
    e1: float = 5.0
    ell: float = 0.0  # mm: the bias the law leans against follows the filter's by the way rolled
    tau: float = 1.0  # s: and besides
    vs: float = 0.0  # mm/s: a ball slower than this within near of its target is left there at once, at the lean that holds it by the filter
    sit: float = 2.0  # mm: until it is farther than out + this
    qd: float = 0.0  # mm: this near its target (0: not)
    qs: float = 60.0  # mm/s: and slower than this a ball is led by softer gains
    qe: float = 20.0
    qv: float = 40.0
    qt: float = 1.0  # s: against a bias that follows the filter's this slowly
    back: float = 0.0  # 1: after a push the lean goes back to where the push began, and the ball's speed is damped, no more
    kd: float = 5.0
    vb: float = 60.0


class Calm(Balancer):
    def __init__(self, *a, g=CalmSpec(), **kw):
        self.g = g
        super().__init__(*a, **kw)

    def reset(self, t=None):
        super().reset(t)
        self.dt, self.s = 0.0, 1.0
        self._forget()
        self.tries, self.b = 0, None

    def shape(self, omega, w_cap):
        super().shape(omega, w_cap)
        self.Kq = gains(replace(self.spec, e=self.g.qe, v=self.g.qv), omega)

    def _forget(self):
        self.bq = None
        self.b = None
        self.past, self.lies, self.lean, self.still, self.swing, self.level = deque(), None, None, False, 0.0, None

    def set_target(self, xy):
        super().set_target(xy)
        self.tries = 0

    def __call__(self, t, est):
        self.dt = 0.0 if self.t is None else max(t - self.t, 0.0)
        if est["ok"]:
            self._look(t, est)
        else:
            self._forget()
        return super().__call__(t, est)

    def _look(self, t, est):
        g, past = self.g, self.past
        if past and t - past[-1][0] < EVERY:
            return
        past.append((t, est["pos"].copy(), self.a.copy()))
        while past[0][0] < t - g.stay - 0.1:
            past.popleft()
        if self.lies is None and g.vs > 0 and self.way is None and math.hypot(*est["vel"]) < g.vs and math.dist(est["pos"], self.r) < g.near:
            self.lies, self.swing = est["pos"].copy(), g.sit / max(g.sw, 1e-9)
            self.lean = _clip(-est["bias"], self.a_cap)
            self.level = self.lean
            past.clear()
            past.append((t, est["pos"].copy(), self.lean.copy()))
        elif self.lies is None:
            y = np.array([p for q, p, _ in past if q >= t - g.stay])
            if past[0][0] > t - g.stay or len(y) < 5:
                return
            c = y.mean(0)
            r = np.hypot(*(y - c).T).max()
            if r < g.within:
                self.lies, self.swing = c, r
        else:
            y = np.array([p for q, p, _ in past if q < t - 0.1])
            if len(y) >= 5:
                self.lies = y.mean(0)
                self.swing = np.hypot(*(y - self.lies).T).max()
            if math.dist(est["pos"], self.lies) > (max(g.out, g.outs) if self.still else g.out) + g.sw * self.swing:
                self.lies = None
                if self.lean is not None and not self.still:
                    self.tries += 1
                self.lean, self.still = None, False
                past.clear()

    def _most(self, d):
        lo, hi = 0.0, 2 * self.a_cap
        for _ in range(12):
            m = (lo + hi) / 2
            lo, hi = (m, hi) if hop(m, self.w_cap, self.g.late) < d + self.g.over else (lo, m)
        return lo

    def _soft(self, est):
        b = est["bias"]
        self.bq = b.copy() if self.bq is None else self.bq + (b - self.bq) * min(1.0, self.dt / self.g.qt)
        K, b = self.Kq, self.bq
        return _clip(-b - (K[0] * (est["pos"] - self.r) + K[1] * est["vel"] + K[2] * (self.x1 + b) + K[3] * (self.a + b)), self.a_cap)

    def _want(self, t, est):
        g = self.g
        self._way(t, est)
        way = self.way
        if way is None and self.lies is not None:
            self.b = None
            if self.lean is None:
                self.lean = np.mean([a for q, _, a in self.past if q >= t - g.look], axis=0)
                self.level = self.lean
            e = self.lies - self.r
            d = math.hypot(*e)
            near = g.near2 if self.tries else g.near
            self.still = d <= (near + g.keep if self.still else near)
            if self.still and g.qd > 0:
                self.lean = None
                return self._soft(est)
            if not self.still:
                lean = _clip(self.lean - e / d * g.ramp * self.dt, self.a_cap)
                if math.dist(lean, self.level) <= self._most(d):
                    self.lean = lean
            return self.lean
        if way is not None:
            self.lean = None
        if g.qd > 0 and way is None:
            e, v = est["pos"] - self.r, math.hypot(*est["vel"])
            if math.hypot(*e) < g.qd * (1.3 if self.bq is not None else 1.0) and v < g.qs * (1.3 if self.bq is not None else 1.0):
                return self._soft(est)
        self.bq = None
        if g.ell > 0:
            b, v = est["bias"], math.hypot(*est["vel"])
            self.b = b.copy() if self.b is None else self.b + (b - self.b) * min(1.0, self.dt * (v / g.ell + 1 / g.tau))
            est = {**est, "bias": self.b}
        self.s = 1.0
        if way is not None and not isinstance(way, Path) and g.e0 > 0:
            r, rd, _ = way.at(t - self.way_t0)
            sp = math.hypot(*rd)
            behind = float((r - est["pos"]) @ rd) / sp if sp > 1.0 else 0.0
            self.s = min(max((g.e0 - behind) / (g.e0 - g.e1), 0.0), 1.0)
            self.way_t0 += self.dt * (1.0 - self.s)
            if self.s < 1.0:
                self.way = _Slow(way, self.s)
                try:
                    return super()._want(t, est)
                finally:
                    if isinstance(self.way, _Slow):
                        self.way = way
        return super()._want(t, est)
