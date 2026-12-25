"""Version 4: gov with a filter whose bias changes with the way the ball rolls, not with time; a held ball's lean grows by the law, not by the filter."""
import math
from collections import deque
from dataclasses import dataclass, replace
from bisect import bisect_right
import numba
import numpy as np
from control.balancer import Balancer, _clip
from control.estimator import _TIME
from control.reference import Path
from gov import _Slow
from win import WinKF, WinSpec


@numba.njit(cache=True)
def replay(ts, A, a2, kap2, w2, X, PP):
    """kfkernel.replay with the bias's walk per second kap2·|v| + w2"""
    for j in range(A.shape[0]):
        dt = ts[j + 1] - ts[j]
        if dt <= 0:
            X[j + 1], PP[j + 1] = X[j], PP[j]
            continue
        h = dt * dt / 2
        x, P = X[j], PP[j]
        v = math.sqrt(x[0, 1] ** 2 + x[1, 1] ** 2)
        for i in range(2):
            X[j + 1, i, 0] = x[i, 0] + dt * x[i, 1] + h * (x[i, 2] + A[j, i])
            X[j + 1, i, 1] = x[i, 1] + dt * (x[i, 2] + A[j, i])
            X[j + 1, i, 2] = x[i, 2]
        F = np.array([[1.0, dt, h], [0.0, 1.0, dt], [0.0, 0.0, 1.0]])
        Q = F @ P @ F.T
        Q[0, 0] += a2 * h * h / dt
        Q[0, 1] += a2 * h
        Q[1, 0] += a2 * h
        Q[1, 1] += a2 * dt
        Q[2, 2] += (kap2 * v + w2) * dt
        PP[j + 1] = Q


@dataclass(frozen=True)
class DistSpec:
    kappa: float = 120.0  # mm/s² per √mm rolled: how fast the bias changes
    walk: float = 100.0  # mm/s² per √s: and besides
    sd: float = 250.0  # mm/s²: how far the bias of a ball let go is from what held it
    back: float = 1.0  # share of what held it, the rest a rolling ball's


class DistKF(WinKF):
    def __init__(self, k, spec, w, q):
        super().__init__(k, spec, w)
        self.q = q

    def _run(self, i, t, x, P, hist):
        """The state x, P at t, replayed to now; the entries before index i are kept."""
        s, q = self.spec, self.q
        later = hist[i:]  # the entries after t
        a0 = hist[i - 1][3] if i > 0 else np.zeros(2)
        ts, aa = [t, *(h[0] for h in later)], [a0, *(h[3] for h in later)]
        m = len(ts)
        X, PP = np.empty((m + 1, 2, 3)), np.empty((m + 1, 3, 3))
        X[0], PP[0] = x, P
        replay(np.array([*ts, self.t]), np.array(aa), s.accel**2, q.kappa**2, q.walk**2, X, PP)
        new = hist[:i]
        new.extend(zip(ts, X[:m], PP[:m], aa, strict=True))
        self.x, self.P, self.hist = X[m], PP[m], deque(new)

    def _step(self, x, P, a, dt):
        X, PP = np.empty((2, 2, 3)), np.empty((2, 3, 3))
        X[0], PP[0] = x, P
        replay(np.array([0.0, dt]), np.asarray(a, float)[None], self.spec.accel**2, self.q.kappa**2, self.q.walk**2, X, PP)
        return X[1], PP[1]

    def _correct(self, t_meas, xy):
        if self.x is not None and t_meas < self.hist[0][0]:
            return
        last = self.fr[-1][0] if self.fr else -9
        if t_meas <= last:
            return
        if t_meas - last > 0.1:
            self.fr.clear()
        U, W = self._input(t_meas)
        self.fr.append((t_meas, xy.copy(), U, W))
        self.seen = max(self.seen, t_meas)
        s = self.spec
        self._noise(t_meas, xy)
        hist = list(self.hist)
        i = bisect_right(hist, t_meas, key=_TIME) - 1
        if self.x is None or i < 0 or hist[i][1] is None:
            x, P = np.column_stack([xy, np.zeros(2), np.zeros(2)]), np.diag([s.meas_mm**2, s.v0**2, s.b0**2])
            i = max(i, -1)
        else:
            t0, x, P, a = hist[i]
            x, P = self._step(x, P, a, t_meas - t0) if t_meas > t0 else (x.copy(), P.copy())
            if self.held:  # it stands: what the plate pulls, something holds
                x[:, 1] = 0.0
                x[:, 2] = -a
                P = np.diag([P[0, 0], 1.0, self.q.sd**2])
                P[0, 0] = min(P[0, 0], s.meas_mm**2)
                K = P[0, 0] / (P[0, 0] + self._noise_var())
                x[:, 0] += K * (xy - x[:, 0])
                P[0, 0] *= 1 - K
            else:
                K = P[:, 0] / (P[0, 0] + self._noise_var())
                x = self._bounded(x + np.outer(xy - x[:, 0], K))
                P = P - np.outer(K, P[0, :])
        self._run(i + 1, t_meas, x, P, hist)
        if len(self.fr) < 4:
            return
        if not self.held:
            v = self.x[:, 1]
            self.bf = self.th[:2] - self.th[2] * v / max(math.hypot(*v), 20.0)
            self._told(t_meas - last)
            er, es = self._fit(True)[0], self._fit(False)[0]
            self.llr = er - es
            if self.llr < -self.win.hold and len(self.fr) == self.fr.maxlen:
                self.held = True
                self.at = deque([f[:2] for f in self.fr], maxlen=5 + int(self.win.base))
        else:
            self.at.append((t_meas, xy.copy()))
            j = self._started()
            if j:
                self.held = False
                x, P = self._launch(j)
                a = self._now(t_meas)
                x[:, 2] = (1 - self.q.back) * x[:, 2] - self.q.back * a
                P[2, 2] = self.q.sd**2
                hist = list(self.hist)
                i = bisect_right(hist, t_meas, key=_TIME) - 1
                self._run(i + 1 if hist[i][0] < t_meas else i, t_meas, x, P, hist)

    def state(self):
        st = super(WinKF, self).state()
        if not st["ok"]:
            return st
        if self.held:
            st["vel"] = np.zeros(2)
        return {**st, "held": self.held, "z": self.z if self.held else 0.0, "level": self.th[:2].copy(), "drag": float(self.th[2])}


@dataclass(frozen=True)
class StepSpec:
    near: float = 5.0  # mm: a ball held this near its target: the plate stands still
    keep: float = 7.0  # mm: until it is this far
    e0: float = 40.0  # mm: this far behind, the way stands
    e1: float = 15.0
    grow: float = 90.0  # 1/s²·mm: the lean on a held ball grows by this for each mm it is off
    fast: float = 3500.0  # mm/s³: at most
    slow: float = 400.0  # at least
    z0: float = 1.5
    z1: float = 3.2


class Dist(Balancer):
    def __init__(self, *a, q=StepSpec(), **kw):
        self.g = q
        super().__init__(*a, **kw)

    def reset(self, t=None):
        super().reset(t)
        self.dt, self.s, self.still, self.was = 0.0, 1.0, False, False
        self.lean = np.zeros(2)

    def __call__(self, t, est):
        self.dt = 0.0 if self.t is None else max(t - self.t, 0.0)
        if not est["ok"]:
            self.was = False
        return super().__call__(t, est)

    def _want(self, t, est):
        g, K = self.g, self.K
        self._way(t, est)
        way, p = self.way, est["pos"]
        r, rd = self.r, np.zeros(2)
        self.s = 1.0
        if way is not None:
            r, rd, _ = way.at(t - self.way_t0)
            if not isinstance(way, Path) and g.e0 > 0:
                sp = math.hypot(*rd)
                behind = float((r - p) @ rd) / sp if sp > 1.0 else 0.0
                self.s = min(max((g.e0 - behind) / (g.e0 - g.e1), 0.0), 1.0)
                self.way_t0 += self.dt * (1.0 - self.s)
        if est["held"]:
            d = math.dist(p, self.r)
            self.still = way is None and d <= (g.keep if self.still else g.near)
            if not self.was:
                self.lean = self.a.copy()
            self.was = True
            if self.still:
                return self.lean
            e = p - r - rd * self.s * K[1] / K[0]
            n = math.hypot(*e)
            if n > 0.5:
                doubt = min(max((est["z"] - g.z0) / (g.z1 - g.z0), 0.0), 1.0)
                rate = min(max(g.grow * n, g.slow), g.fast) * (1 - doubt)
                self.lean = _clip(self.lean - e / n * rate * self.dt, self.a_cap)
            return self.lean
        self.was = self.still = False
        if self.s < 1.0:
            self.way = _Slow(way, self.s)
            try:
                return super()._want(t, est)
            finally:
                if isinstance(self.way, _Slow):
                    self.way = way
        return super()._want(t, est)
