"""Version 6: a ball that stays within a few mm for a while is `held` (by a dip or by friction, it does not matter which): the plate does not react to its swing, it stands still when the ball lies near enough,
else its lean grows steadily, no farther than the jump it may bring; a ball that leaves is taken over by the present law from a new start of the filter."""
import math
from collections import deque
from dataclasses import dataclass, replace
import numpy as np
from bisect import bisect_right
from control import kfkernel
from control.balancer import Balancer, _clip
from control.estimator import _TIME, BallKF
from control.reference import Path
from gov import _Slow


@dataclass(frozen=True)
class ConfSpec:
    stay: float = 0.25  # s: a ball this long
    d_in: float = 4.0  # mm: within this of its mean is held
    d_out: float = 1.5  # mm: until it is this far from where it lay
    sw: float = 1.0  # and this share of how far it swung
    v0: float = 60.0  # mm/s: sd of its speed at the start of what is fitted
    b_sd: float = 200.0  # mm/s²: least sd of its bias then
    launch: float = 0.0  # 0: the filter goes on
    back: float = 0.5  # share of what held it in the bias's mean
    v_tell: float = 40.0
    d0: float = 150.0
    f0: float = 100.0


class ConfKF(BallKF):
    def __init__(self, k, spec, q=ConfSpec()):
        super().__init__(k, spec)
        self.q = q
        self.fr = deque()
        self.held, self.c = False, np.zeros(2)
        self.th, self.C = np.array([0.0, 0.0, q.f0]), np.diag([q.d0**2, q.d0**2, q.f0**2])
        self.why = 0

    def restart(self):
        super().restart()
        self.fr.clear()
        self.held = False

    def _correct(self, t_meas, xy):
        if self.x is not None and t_meas < self.hist[0][0]:
            return
        last = self.fr[-1][0] if self.fr else -9.0
        if t_meas <= last:
            return
        q = self.q
        if t_meas - last > 0.1:
            self.fr.clear()
            self.held = False
        super()._correct(t_meas, xy)
        self.fr.append((t_meas, xy.copy()))
        while self.fr[0][0] < t_meas - q.stay - 0.1:
            self.fr.popleft()
        t = np.array([f[0] for f in self.fr])
        y = np.array([f[1] for f in self.fr])
        if not self.held:
            self._told(t_meas - last)
            w = t >= t_meas - q.stay
            if t[0] > t_meas - q.stay or not w.any():
                return
            c = y[w].mean(0)
            if np.hypot(*(y[w] - c).T).max() < q.d_in:
                self.held, self.c, self.swing = True, c, np.hypot(*(y[w] - c).T).max()
        else:
            old = t < t_meas - 0.1
            if old.any():
                self.c = y[old].mean(0)
                self.swing = np.hypot(*(y[old] - self.c).T).max()
            if math.dist(y[-2:].mean(0), self.c) > q.d_out + q.sw * self.swing:
                self.held = False
                if q.launch:
                    self._launch(t, y)

    def _told(self, dt):
        """The level d and the drag f from the bias of a ball that rolls: b = d − f·v/|v|."""
        x = self.x
        v = math.hypot(x[0, 1], x[1, 1])
        if v < self.q.v_tell or not 0 < dt < 0.1:
            return
        u = x[:, 1] / v
        for i in range(2):
            H = np.array([i == 0, i == 1, -u[i]], float)
            K = self.C @ H / (H @ self.C @ H + 100.0**2 * 0.15 / dt)
            self.th = self.th + K * (x[i, 2] - H @ self.th)
            self.C = self.C - np.outer(K, H @ self.C)
        self.th[2] = max(self.th[2], 0.0)

    def _launch(self, t, y):
        """The filter begins anew from the frames since the ball lay still: from there with the pull of the plate, a bias that is not known."""
        q = self.q
        m = min(len(t), 14)
        t, y = t[-m:] - t[-1], y[-m:]
        hist = list(self.hist)
        i = max(bisect_right(hist, self.fr[-1][0], key=_TIME) - 1, 0)
        a = hist[i][3]
        d = np.hypot(*(y - self.c).T)
        near = np.flatnonzero(d < 0.5 * q.d_out)
        j = int(near[-1]) if len(near) else 0  # the last frame that lay there
        u = (y[-1] - self.c) / max(math.dist(y[-1], self.c), 1e-6)
        free = self.th[:2] - self.th[2] * u
        hold = -a
        b = q.back * hold + (1 - q.back) * free
        sd = max(q.b_sd, math.dist(hold, free) / 2)
        t, y = t[max(j - 1, 0):], y[max(j - 1, 0):]
        t0 = t[0]
        s = t - t0
        n = len(s)
        H = np.column_stack([np.ones(n), s, s * s / 2])
        Q = np.diag([1.0, q.v0**2, sd**2])
        r = max(self.r, 0.07**2)
        G = Q @ H.T @ np.linalg.inv(H @ Q @ H.T + r * np.eye(n))
        z = y - y[0] - np.outer(s * s / 2, a + b)
        x = (G @ z).T
        P = Q - G @ H @ Q
        F = np.array([[1.0, s[-1], s[-1] ** 2 / 2], [0, 1.0, s[-1]], [0, 0, 1.0]])
        x[:, 0] += y[0]
        x[:, 2] += a + b
        x = x @ F.T
        x[:, 2] -= a
        P = F @ P @ F.T
        self._begin(self.fr[-1][0], self._bounded(x), P)

    def _begin(self, t, x, P):
        s = self.spec
        hist = list(self.hist)
        i = bisect_right(hist, t, key=_TIME) - 1
        later = hist[i:]
        ts, aa = [t, *(h[0] for h in later[1:])], [h[3] for h in later]
        m = len(ts)
        X, PP = np.empty((m + 1, 2, 3)), np.empty((m + 1, 3, 3))
        X[0], PP[0] = x, P
        kfkernel.replay(np.array([*ts, self.t]), np.array(aa), s.accel**2, s.bias_walk**2, X, PP)
        new = hist[:i]
        new.extend(zip(ts, X[:m], PP[:m], aa, strict=True))
        self.x, self.P, self.hist = X[m], PP[m], deque(new)

    def state(self):
        st = super().state()
        if not st["ok"]:
            return st
        lies = self.c if self.held else st["pos"]
        return {**st, "held": self.held, "lies": np.array(lies), "level": self.th[:2].copy(), "drag": float(self.th[2])}


@dataclass(frozen=True)
class LeanSpec:
    near: float = 5.0  # mm: the plate stands under a ball held this near its target
    keep: float = 2.0  # mm more: until it is this far
    ramp: float = 1000.0  # mm/s³: the lean on a held ball grows by this
    over: float = 6.0  # mm: how far past its target a jump may end
    late: float = 0.12  # s from the break until the lean falls
    e0: float = 40.0
    e1: float = 15.0
    mean: float = 1.0  # 1: the lean on a held ball starts at its mean over the last `look` s
    look: float = 0.3
    near2: float = 8.0  # mm: near, for one that has been pushed since the target was set
    calm: float = 0.0  # mm/s: a ball slower than this, within near of its target, is left to the plate's level (0: not)
    cv: float = 5.0  # 1/s: and slowed by this
    ell: float = 0.0  # mm: the bias the law leans against follows the filter's by the way rolled (0: at once)
    tau: float = 0.5  # s: and besides
    soft: float = 0.0  # mm/s³: a standing plate goes back to level this fast


def hop(a, J, late):
    v0, x0 = a * late, a * late * late / 2
    t = (a + math.sqrt(a * a + 2 * J * v0)) / J
    return x0 + v0 * t + a * t * t / 2 - J * t**3 / 6


class Conf(Balancer):
    def __init__(self, *a, g=LeanSpec(), **kw):
        self.g = g
        super().__init__(*a, **kw)

    def reset(self, t=None):
        super().reset(t)
        self.dt, self.s, self.still, self.lean, self.tries = 0.0, 1.0, False, None, 0
        self.b, self.rest_lean = None, None
        self.past = deque()

    def set_target(self, xy):
        super().set_target(xy)
        self.tries = 0

    def __call__(self, t, est):
        self.dt = 0.0 if self.t is None else max(t - self.t, 0.0)
        self.past.append((t, self.a))
        while self.past[0][0] < t - self.g.look:
            self.past.popleft()
        if not est["ok"]:
            self.lean, self.still, self.b, self.rest_lean = None, False, None, None
        return super().__call__(t, est)

    def _most(self, d):
        """The most net pull (mm/s²) whose jump ends within `over` past a target d mm away."""
        lo, hi = 0.0, 2 * self.a_cap
        for _ in range(12):
            m = (lo + hi) / 2
            lo, hi = (m, hi) if hop(m, self.w_cap, self.g.late) < d + self.g.over else (lo, m)
        return lo

    def _want(self, t, est):
        g = self.g
        self._way(t, est)
        way = self.way
        if way is None and est["held"]:
            if self.lean is None:
                self.lean = np.mean([a for _, a in self.past], axis=0) if g.mean else self.a.copy()
            self.b, self.rest_lean = None, None
            e = est["lies"] - self.r
            d = math.hypot(*e)
            near = g.near2 if self.tries else g.near
            self.still = d <= (near + g.keep if self.still else near)
            if not self.still:
                lean = _clip(self.lean - e / d * g.ramp * self.dt, self.a_cap)
                net, was, most = lean + est["level"], self.lean + est["level"], self._most(d)
                if math.hypot(*net) <= max(most, math.hypot(*was)):
                    self.lean = lean
            return self.lean
        if self.lean is not None and not self.still:
            self.tries += 1
        self.lean, self.still = None, False
        if g.ell > 0:
            v = math.hypot(*est["vel"])
            b = est["bias"]
            self.b = b.copy() if self.b is None else self.b + (b - self.b) * min(1.0, self.dt * (v / g.ell + 1 / g.tau))
            est = {**est, "bias": self.b}
        if way is None and g.calm > 0 and math.dist(est["pos"], self.r) < g.near and math.hypot(*est["vel"]) < g.calm:
            if self.rest_lean is None:
                self.rest_lean = self.a.copy()
            return _clip(self.rest_lean - g.cv * est["vel"], self.a_cap)
        self.rest_lean = None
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
