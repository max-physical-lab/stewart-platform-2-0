"""Version 5: gov, whose plate stands under a held ball within a distance that grows with each try, and pushes a held ball farther out with a cut error; its bias may walk with the way rolled."""
import math
from dataclasses import dataclass, replace
import numpy as np
from control.balancer import _clip
from control.reference import Path
from dist import DistKF, DistSpec
from gov import Gov, GovKF, GovSpec, _Slow


@dataclass(frozen=True)
class RestSpec:
    grow: float = 1.0  # mm: the distance grows by this each time a held ball was pushed
    most: float = 9.0  # mm: up to this
    ec: float = 8.0  # mm: a held ball's error is cut to this (0: not)
    vz: float = 0.0  # 1: a standing plate waits for the bias too


class Rest(Gov):
    def __init__(self, *a, rs=RestSpec(), **kw):
        self.rs = rs
        super().__init__(*a, **kw)

    def reset(self, t=None):
        super().reset(t)
        self.tries, self.was, self.goal_was = 0, False, None

    def set_target(self, xy):
        super().set_target(xy)
        self.tries = 0

    def _want(self, t, est):
        g, q = self.g, self.rs
        self._way(t, est)
        way = self.way
        if est["held"] != self.was:
            if self.was and way is None and not self.still:
                self.tries += 1  # (pushed loose)
            self.was = bool(est["held"])
        if way is not None or not est["held"]:
            return super()._want(t, est)
        d = math.dist(est["pos"], self.r)
        near = min(g.near + q.grow * self.tries, max(q.most, g.near))
        self.still = d <= (near + g.keep - g.near if self.still else near)
        if self.still:
            return self.a.copy()
        if q.ec > 0:
            K, b = self.K, est["bias"]
            e = _clip(est["pos"] - self.r, q.ec)
            u = -b - (K[0] * e + K[1] * est["vel"] + K[2] * (self.x1 + b) + K[3] * (self.a + b))
            return _clip(u, self.a_cap)
        near0, self.g = self.g, replace(g, near=0.0)
        try:
            return super()._want(t, est)
        finally:
            self.g = near0
