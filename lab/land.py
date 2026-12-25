"""Version 8: near its target a slow ball is let down: the plate goes to the level the ball has shown, with a little damping, and the ball comes to rest in the dip it is in;
one that then lies too far off is pushed by a steadily growing lean, and let down again. Far off or fast: the present law."""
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
class LandSpec:
    r1: float = 8.0  # mm: a ball that would stop this near its target is let down
    r2: float = 12.0  # mm: until it would stop farther off than this
    v1: float = 80.0  # mm/s: and is slower than this
    late: float = 0.1  # s: the lean of now acts on it this long
    fmin: float = 60.0  # mm/s²: the drag counted on, at least
    qe: float = 20.0
    qv: float = 40.0
    near: float = 9.0  # mm: a ball that lies this near is left
    near2: float = 9.0
    stay: float = 0.15
    within: float = 1.5
    ramp: float = 1500.0
    over: float = 6.0
    hlate: float = 0.12
    e0: float = 15.0
    e1: float = 5.0
    v_tell: float = 40.0
    d0: float = 100.0
    f0: float = 100.0
    early: float = 0.0  # s before the way's end from which on it may be let down
    frac: float = 1.0  # share of the level's estimate that is believed


class Land(Balancer):
    def __init__(self, *a, g=LandSpec(), **kw):
        self.g = g
        self.th, self.C = np.array([0.0, 0.0, g.f0]), np.diag([g.d0**2, g.d0**2, g.f0**2])
        super().__init__(*a, **kw)

    def reset(self, t=None):
        super().reset(t)
        self.dt, self.s, self.down, self.tries = 0.0, 1.0, False, 0
        self.past, self.lies, self.push, self.told_t = deque(), None, None, None

    def shape(self, omega, w_cap):
        super().shape(omega, w_cap)
        self.Kq = gains(replace(self.spec, e=self.g.qe, v=self.g.qv), omega)

    def set_target(self, xy):
        super().set_target(xy)
        self.tries, self.down, self.push = 0, False, None

    def __call__(self, t, est):
        self.dt = 0.0 if self.t is None else max(t - self.t, 0.0)
        if est["ok"]:
            if self.told_t is None or t - self.told_t >= EVERY:
                self._told(est, 0.0 if self.told_t is None else t - self.told_t)
                self._look(t, est)
                self.told_t = t
        else:
            self.past.clear()
            self.lies, self.push, self.down = None, None, False
        return super().__call__(t, est)

    def _told(self, est, dt):
        v = math.hypot(*est["vel"])
        if v < self.g.v_tell or not 0 < dt < 0.1:
            return
        u = est["vel"] / v
        r = 180.0**2 * 6.0 / (v * dt)  # (a new place every 6 mm)
        for i in range(2):
            H = np.array([i == 0, i == 1, -u[i]], float)
            K = self.C @ H / (H @ self.C @ H + r)
            self.th = self.th + K * (est["bias"][i] - H @ self.th)
            self.C = self.C - np.outer(K, H @ self.C)
        self.th[2] = max(self.th[2], 0.0)

    def _look(self, t, est):
        g, past = self.g, self.past
        past.append((t, est["pos"].copy()))
        while past[0][0] < t - g.stay:
            past.popleft()
        y = np.array([p for _, p in past])
        c = y.mean(0)
        self.lies = c if past[-1][0] - past[0][0] > 0.9 * g.stay and np.hypot(*(y - c).T).max() < g.within else None

    def _most(self, d):
        lo, hi = 0.0, 2 * self.a_cap
        for _ in range(12):
            m = (lo + hi) / 2
            lo, hi = (m, hi) if hop(m, self.w_cap, self.g.hlate) < d + self.g.over else (lo, m)
        return lo

    def _stop(self, est, lev):
        """How far off its target the ball would stop on a plate gone level."""
        g, v = self.g, est["vel"]
        n = math.hypot(*v)
        f = max(self.th[2], g.fmin)
        v = v + (self.a + lev) * g.late * 0.5
        n = math.hypot(*v)
        return math.hypot(*(est["pos"] - self.r + v * g.late + v * n / (2 * f)))

    def _want(self, t, est):
        g = self.g
        self._way(t, est)
        way = self.way
        lev = self.th[:2] * g.frac
        near_end = way is None or (not isinstance(way, Path) and not way.thrown and way.duration - (t - self.way_t0) < g.early)
        if near_end:
            if self.push is not None:
                if self.lies is None:
                    self.push = None
                    self.tries += 1
                else:
                    e = self.lies - self.r
                    d = math.hypot(*e)
                    lean = self.push - e / max(d, 1e-6) * g.ramp * self.dt
                    if math.hypot(*(lean + lev)) <= self._most(d):
                        self.push = lean
                    return self.push
            fast = math.hypot(*est["vel"])
            stop = self._stop(est, lev)
            self.down = fast < g.v1 * (1.3 if self.down else 1.0) and stop < (g.r2 if self.down else g.r1)
            if self.lies is not None and math.dist(self.lies, self.r) > (g.near2 if self.tries else g.near):
                self.push = self.a.copy()
                return self.push
            if self.down or self.lies is not None:
                K = self.Kq
                return _clip(-lev - (K[0] * (est["pos"] - self.r) + K[1] * est["vel"] + K[2] * (self.x1 + lev) + K[3] * (self.a + lev)), self.a_cap)
        else:
            self.push, self.down = None, False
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
