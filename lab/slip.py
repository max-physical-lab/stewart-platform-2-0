"""The law there is, on the filter that knows what rolls (roll.py): it leans against the pull of the place the ball is at, and (kd) the drag along its way."""
import math
from collections import deque
from dataclasses import dataclass
import numpy as np
import roll
from control.balancer import Balancer, _clip
from control.reference import Path
from gov import _Slow


class RollKF:
    def __init__(self, k, spec):
        self.S = roll.spec(**spec)
        self.x = None
        self.t, self.seen = 0.0, -np.inf
        self.T, self.A = deque(), deque()  # the steps that end after the state's instant
        self.H, self.B = np.zeros(6), np.zeros((roll.M, 3))
        self.H[3] = 0.04
        self.X, self.P, self.ta = np.zeros(roll.N), np.zeros((roll.N, roll.N)), 0.0

    def predict(self, t, a):
        if t <= self.t:
            return
        a = np.array(a, float)
        self.T.append(t); self.A.append(a)
        if self.x is not None:
            if self.lies:
                roll.lying(self.x, a[0], a[1], self.S)
            else:
                roll.prop(self.x, self.P, a[0], a[1], t - self.t, self.S, False)
        else:
            while self.T and self.T[0] < t - 0.15:
                self.T.popleft(); self.A.popleft()
        self.t = t

    def correct(self, t, z):
        S = self.S
        if self.x is None:
            roll.begin(self.X, self.P, self.H, z[0], z[1], S)
            self.ta = t
            self.B[0] = t, z[0], z[1]
            self.H[4] = 1
        elif t <= self.ta:
            return
        else:
            a = self.A[0] if self.A else np.zeros(2)
            while self.ta < t - 1e-12:
                a = self.A[0]
                e = min(self.T[0], t)
                if e > self.ta:
                    if self.H[0] > 0:
                        roll.lying(self.X, a[0], a[1], S)
                    else:
                        roll.prop(self.X, self.P, a[0], a[1], e - self.ta, S, True)
                    self.ta = e
                if self.T[0] <= t:
                    self.T.popleft(); self.A.popleft()
                    if not self.T:
                        break
            self.ta = t
            roll.frame(self.X, self.P, self.H, self.B, t, z[0], z[1], a[0], a[1], S)
        while self.T and self.T[0] <= self.ta:
            self.T.popleft(); self.A.popleft()
        self.seen = max(self.seen, t)
        self.x = self.X.copy()
        self.lies = self.H[0] > 0
        tt = self.ta
        for te, a in zip(self.T, self.A):
            if self.lies:
                roll.lying(self.x, a[0], a[1], S)
            else:
                roll.prop(self.x, self.P, a[0], a[1], te - tt, S, False)
            tt = te

    def state(self):
        if self.x is None:
            return {"ok": False}
        x = self.x
        return {"ok": True, "pos": x[:2].copy(), "vel": x[2:4].copy(), "bias": x[4:6].copy(), "level": x[6:8].copy(), "drag": float(x[8]), "gain": float(x[9]), "held": bool(self.lies),
                "sigma": float(np.sqrt(self.P[0, 0])), "seen": self.seen}


@dataclass(frozen=True)
class SlipSpec:
    kd: float = 1.0  # share of the drag leant against
    vd: float = 10.0  # mm/s: from this speed on all of it
    near: float = 5.0  # mm: a ball that lies this near its target is left there, the plate where nothing pulls it
    ramp: float = 1000.0  # mm/s³: farther off the push on it grows like this
    p0: float = 1.0  # from this share of the feedback's own
    e0: float = 15.0  # mm: this far behind, the way stands (0: it never waits)
    e1: float = 5.0


class Slip(Balancer):
    def __init__(self, *a, g=SlipSpec(), **kw):
        self.g = g
        super().__init__(*a, **kw)

    def reset(self, t=None):
        super().reset(t)
        self.dt, self.push = 0.0, None

    def __call__(self, t, est):
        self.dt = 0.0 if self.t is None else max(t - self.t, 0.0)
        return super().__call__(t, est)

    def _want(self, t, est):
        g, v, pull = self.g, est["vel"], est["bias"]
        self._way(t, est)
        way = self.way
        if est["held"] and way is None:
            e = est["pos"] - self.r
            d = math.hypot(*e)
            if d <= g.near:
                self.push = None
                return _clip(-pull, self.a_cap)
            self.push = g.p0 * self.K[0] * d if self.push is None else self.push + g.ramp * self.dt
            return _clip(-pull - self.push * e / d, self.a_cap)
        self.push = None
        est = {**est, "bias": pull - g.kd * est["drag"] * v / max(math.hypot(*v), g.vd)}
        if way is not None and not isinstance(way, Path) and g.e0 > 0:
            r, rd, _ = way.at(t - self.way_t0)
            sp = math.hypot(*rd)
            behind = float((r - est["pos"]) @ rd) / sp if sp > 1.0 else 0.0
            s = min(max((g.e0 - behind) / (g.e0 - g.e1), 0.0), 1.0)
            self.way_t0 += self.dt * (1.0 - s)
            if s < 1.0:
                self.way = _Slow(way, s)
                try:
                    return super()._want(t, est)
                finally:
                    if isinstance(self.way, _Slow):
                        self.way = way
        return super()._want(t, est)
