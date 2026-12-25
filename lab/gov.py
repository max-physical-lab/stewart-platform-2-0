"""Version 3: the present law; the way waits for a ball that is held, the plate stands still under one held near its target, and the integral lets go with the ball."""
import math
from dataclasses import dataclass, replace
import numpy as np
from control.balancer import Balancer, _clip
from control.reference import Path
from win import WinKF, WinSpec


@dataclass(frozen=True)
class GovSpec:
    near: float = 5.0  # mm: a ball held this near its target: the plate stands still (0: off)
    keep: float = 7.0  # mm: until it is this far
    e0: float = 40.0  # mm: this far behind, the way stands (0: it never waits)
    e1: float = 15.0  # mm: from here on it is slower
    back: float = 0.5  # share of a held ball's bias kept when it is let go (1: all, 0: a rolling ball's)


class GovKF(WinKF):
    """The present filter, and whether the ball is held; the bias of one let go is between what held it and a rolling ball's."""

    def __init__(self, k, spec, w, back):
        super().__init__(k, spec, w)
        self.keep = back

    def _launch(self, j):
        x, P = super()._launch(j)
        old = self.x[:, 2]
        new = x[:, 2] + self.keep * (old - x[:, 2])
        d = math.hypot(*(old - x[:, 2])) / 2
        x[:, 2] = new
        P[2, 2] = max(self.win.b_free**2, d * d)
        return x, P

    def _begin(self, t, x, P):
        if self.keep >= 1:
            return
        super()._begin(t, x, P)

    def state(self):
        st = super(WinKF, self).state()
        return {**st, "held": self.held, "level": self.th[:2].copy(), "drag": float(self.th[2])} if st["ok"] else st


class Gov(Balancer):
    def __init__(self, *a, gov=GovSpec(), **kw):
        self.g = gov
        super().__init__(*a, **kw)

    def reset(self, t=None):
        super().reset(t)
        self.dt, self.s, self.still = 0.0, 1.0, False

    def __call__(self, t, est):
        self.dt = 0.0 if self.t is None else max(t - self.t, 0.0)
        return super().__call__(t, est)

    def _want(self, t, est):
        g = self.g
        self._way(t, est)
        way = self.way
        if way is None and g.near > 0:
            d = math.dist(est["pos"], self.r)
            self.still = est["held"] and d <= (g.keep if self.still else g.near)
            if self.still:
                return self.a.copy()
        else:
            self.still = False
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


class _Slow:
    """A way walked at the share s of its speed."""

    def __init__(self, way, s):
        self.way, self.s, self.thrown, self.target, self.duration = way, s, way.thrown, way.target, way.duration

    def at(self, tau):
        r, v, a = self.way.at(tau)
        return r, v * self.s, a * self.s**2
