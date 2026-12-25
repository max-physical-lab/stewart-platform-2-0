"""A filter that tells a ball that is held from one that rolls, by a window of its last frames; and the law that uses it."""
import math
from collections import deque
from dataclasses import dataclass, replace
from bisect import bisect_right
import numpy as np
from ruckig import InputParameter
from control import kfkernel
from control.balancer import Balancer, ControlSpec, _clip
from control.estimator import _TIME, BallKF, KFSpec
from control.pointplan import PointPlan, _solved
from control.reference import Path


@dataclass(frozen=True)
class WinSpec:
    n: float = 9  # frames looked at
    drift: float = 4.0  # mm/s: a held ball moves this slowly
    v_free: float = 150.0  # mm/s: and one that rolls this fast
    b_free: float = 150.0  # mm/s²: how far its bias is from the one it had when it was caught
    let: float = 4.0  # log of the likelihood ratio: it rolls
    hold: float = 3.0  # it is held
    r_min: float = 0.07  # mm: the least noise a frame is trusted to
    z: float = 3.7  # σ: the start of a roll in the last frames
    base: float = 8  # frames it is measured from
    v_tell: float = 40.0  # mm/s: a ball this fast tells of the level and of its drag
    d0: float = 150.0  # mm/s²: the level's first uncertainty per axis
    f0: float = 100.0  # mm/s²: the drag's first value and uncertainty


class WinKF(BallKF):
    def __init__(self, k, spec=KFSpec(), w=WinSpec()):
        super().__init__(k, spec)
        self.win = w
        self.fr = deque(maxlen=int(w.n))  # (t, xy, U, W): U, W the input's first and second integral at t
        self.u = (0.0, np.zeros(2), np.zeros(2))  # (t, U, W) at the last frame
        self.z = 0.0
        self.held, self.bf, self.llr = False, np.zeros(2), 0.0
        self.th, self.C = np.array([0.0, 0.0, w.f0]), np.diag([w.d0**2, w.d0**2, w.f0**2])

    def restart(self):
        super().restart()
        self.fr.clear()
        self.held = False

    def _input(self, t):
        """U, W at t from those at the last frame, by the inputs kept."""
        t0, U, W = self.u
        if t0 < (self.hist[0][0] if self.hist else t):
            t0 = self.hist[0][0] if self.hist else t
        hist = list(self.hist)
        i = max(bisect_right(hist, t0, key=_TIME) - 1, 0)
        while t0 < t - 1e-12 and i < len(hist):
            t1 = hist[i + 1][0] if i + 1 < len(hist) else self.t
            t1 = min(t1, t)
            d = t1 - t0
            if d > 0:
                a = hist[i][3]
                W = W + U * d + a * d * d / 2
                U = U + a * d
                t0 = t1
            i += 1
        self.u = (t, U, W)
        return U, W

    def _fit(self, rolls):
        """(log evidence, x (2,3), P) of the window under a hypothesis, at its last frame."""
        w = self.win
        t = np.array([f[0] for f in self.fr]) - self.fr[-1][0]
        y = np.array([f[1] for f in self.fr])
        r = max(self.r, w.r_min**2)
        if rolls:
            U, W = self.fr[-1][2:]
            y = y - np.array([f[3] - W - U * q for f, q in zip(self.fr, t)]) - 0.5 * np.outer(t * t, self.bf)
            H = np.column_stack([np.ones_like(t), t, t * t / 2])
            Q = np.diag([1e4, w.v_free**2, w.b_free**2])
        else:
            H = np.column_stack([np.ones_like(t), t])
            Q = np.diag([1e4, w.drift**2])
        m = y.mean(0)
        S = H @ Q @ H.T + r * np.eye(len(t))
        Si = np.linalg.inv(S)
        d = y - m
        ev = -0.5 * float(np.einsum("ij,ik,kj->", d, Si, d)) - float(np.linalg.slogdet(S)[1])
        G = Q @ H.T @ Si
        x = (G @ d).T
        x[:, 0] += m
        P = Q - G @ H @ Q
        if rolls:
            x[:, 2] += self.bf
        return ev, x, P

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
        super()._correct(t_meas, xy)
        if len(self.fr) < 4:
            return
        if not self.held:
            v = self.x[:, 1]
            self.bf = self.th[:2] - self.th[2] * v / max(math.hypot(*v), 20.0)
        if not self.held:
            self._told(t_meas - last)
        er, x, P = self._fit(True)
        es, xs, _ = self._fit(False)
        self.llr = er - es
        if self.held:
            self.at.append((t_meas, xy.copy()))
            j = self._started()
            if j:
                self.held = False
                x, P = self._launch(j)
                self._begin(t_meas, x, P)
        elif not self.held and self.llr < -self.win.hold and len(self.fr) == self.fr.maxlen:
            self.held = True
            self.at = deque([f[:2] for f in self.fr], maxlen=5 + int(self.win.base))
        if self.held:
            self.ps = np.mean([y for _, y in list(self.at)[-6:]], axis=0)

    def _told(self, dt):
        """The level d and the drag f from the bias of a ball that rolls: b = d − f·v/|v|."""
        x = self.x
        v = math.hypot(x[0, 1], x[1, 1])
        if v < self.win.v_tell or not 0 < dt < 0.1:
            return
        u = x[:, 1] / v
        for i in range(2):
            H = np.array([i == 0, i == 1, -u[i]], float)
            K = self.C @ H / (H @ self.C @ H + 100.0**2 * 0.15 / dt)
            self.th = self.th + K * (x[i, 2] - H @ self.th)
            self.C = self.C - np.outer(K, H @ self.C)
        self.th[2] = max(self.th[2], 0.0)

    def _started(self):
        """How many frames ago the ball began to roll (0: it has not): matched to a motion that grows as the time squared."""
        w = self.win
        t = np.array([f[0] for f in self.at])
        y = np.array([f[1] for f in self.at])
        r = max(self.r, w.r_min**2)
        self.z = 0.0
        net = self._now(t[-1]) + self.th[:2]
        n = math.hypot(*net)
        way = net / n if n > 200.0 else None
        for j in range(1, 6):
            n = len(t) - j
            if n < 3:
                break
            n = min(n, int(w.base))
            old = y[-j - n : -j].mean(0)
            s = ((np.arange(1, j + 1)) / j) ** 2
            m = s @ (y[-j:] - old)
            z = max(float(m @ way) + 0.6 * math.sqrt(r * (s @ s)), 0.0) if way is not None else math.hypot(*m)
            creep = w.drift * (t[-j:] - t[-j - n : -j].mean()) @ s
            z = (z - creep) / math.sqrt(r * (s @ s + s.sum() ** 2 / n))
            self.z = max(self.z, z)
            if z > w.z:
                return j
        return 0

    def _launch(self, j):
        w = self.win
        m = min(len(self.at), j + 3)
        t = np.array([f[0] for f in self.at])[-m:] - self.at[-1][0]
        y = np.array([f[1] for f in self.at])[-m:]
        old = np.mean([f[1] for f in list(self.at)[: len(self.at) - j]], axis=0)
        r = max(self.r, w.r_min**2)
        a = self._now(self.at[-1][0]) + self.th[:2]
        n = math.hypot(*a)
        H = np.column_stack([np.ones_like(t), t, t * t / 2])
        Q = np.diag([100.0, w.v_free**2, (0.5 * n + 100.0) ** 2])
        S = H @ Q @ H.T + r * np.eye(m)
        G = Q @ H.T @ np.linalg.inv(S)
        d = y - old - 0.5 * np.outer(t * t / 2, a)
        x = (G @ d).T
        x[:, 0] += old
        u = x[:, 1] / max(math.hypot(*x[:, 1]), 20.0)
        x[:, 2] = self.th[:2] - self.th[2] * u
        P = Q - G @ H @ Q
        P[2, :] = P[:, 2] = 0.0
        P[2, 2] = w.b_free**2
        return x, P

    def _now(self, t):
        hist = list(self.hist)
        return hist[max(bisect_right(hist, t, key=_TIME) - 1, 0)][3]

    def _begin(self, t, x, P):
        """The filter's state at t is x, P: replayed to now."""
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
        if self.held:
            st = {**st, "pos": self.ps.copy(), "vel": np.zeros(2), "bias": self.th[:2].copy()}
        return {**st, "held": float(self.held), "z": self.z if self.held else 0.0, "level": self.th[:2].copy(), "drag": float(self.th[2])}


def rel_plan(p, v, a, a_max, j_max, v_max):
    """The quickest way to nothing from the state (p, v, a) (2,) each, in both axes."""
    best = None
    dx, dy = np.abs(p) + 1e-3
    for split in (min(max(math.degrees(math.atan2(dy, dx)), 8.0), 82.0), 25.0, 45.0, 65.0):
        part = np.array([math.cos(math.radians(split)), math.sin(math.radians(split))])
        inp = InputParameter(2)
        inp.current_velocity, inp.current_acceleration, inp.target_position = v, a, -p
        inp.max_velocity, inp.max_acceleration, inp.max_jerk = v_max * part, a_max * part, j_max * part
        t = _solved(inp)
        if t is not None and (best is None or t.duration < best.duration):
            best = PointPlan(t, p, np.eye(2), np.zeros(2))
    return best


@dataclass(frozen=True)
class CatchSpec:
    near: float = 5.0
    ramp: float = 3500.0  # mm/s³
    slow: float = 800.0  # mm/s³: where the ball could no longer be stopped at its target
    z0: float = 1.5  # σ of a ball's first motion: from here the lean grows more slowly
    z1: float = 3.2  # and here it falls as fast as it can
    every: float = 0.05  # s from one look at the way back to the next
    fade: float = 600.0  # mm/s³: how the extra lean goes again
    ahead: float = 0.108  # s until the plate can begin to turn back
    again: float = 6
    a_loose: float = 0.8
    j_loose: float = 0.8
    late: float = 0.12  # s from a ball's first motion until the plate's lean falls
    land: float = 3.0  # mm: a ball that would stop this near its target on a plate gone level is let stop
    far: float = 15.0  # mm: from here on a ball let go is led back
    slack: float = 5.0  # mm: how far past its target a ball may be let go
    small: float = 10.0  # mm: from here on it is moved whatever it takes


def hop(a, J, late):
    v0, x0 = a * late, a * late * late / 2
    t = (a + np.sqrt(a * a + 2 * J * v0)) / J
    return x0 + v0 * t + a * t * t / 2 - J * t**3 / 6


class Catch(Balancer):
    """The ball's way = where it is to be (target, path) + a way back to it (`rel`) from where it was let go."""

    def __init__(self, *a, catch=CatchSpec(), **kw):
        self.q = catch
        super().__init__(*a, **kw)

    def reset(self, t=None):
        super().reset(t)
        self.was = False
        self.push = np.zeros(2)  # mm/s²: the lean beyond the feedback's, on a held ball
        self.rel, self.rel_t0 = None, 0.0
        self.left, self.for_ = False, None
        self.h = 0.0
        self.landing = False

    def __call__(self, t, est):
        self.h = 0.0 if self.t is None else max(t - self.t, 0.0)
        return super().__call__(t, est)

    def _want(self, t, est):
        q, K = self.q, self.K
        held = est["held"] > 0.5
        b, p, v = est["bias"], est["pos"], est["vel"]
        path = self.path
        if self.for_ is None or not np.array_equal(self.for_, self.r):
            self.for_, self.left = self.r.copy(), False
            if not held:
                self.rel = None
        flown = self.thrown is not None or (self.way is not None and getattr(self.way, "thrown", False))
        if held and path is None and not flown:  # no way runs while the ball is held
            self.way, self.walked, self.way_due = None, None, False
        elif self.was and not held and path is None and not flown:
            self.way, self.walked, self.way_due = None, None, False
        self._way(t, est)
        g, gd, f = self.r, np.zeros(2), [np.zeros(2)] * 3
        if (way := self.way) is not None:
            tau = t - self.way_t0
            g, gd = way.at(tau)[:2]
            f = [way.at(tau + self.lag + n / self.omega)[2] for n in range(3)]
        if held:
            self.rel = None
            e = p - g
            d = math.hypot(e[0], e[1])
            moving = path is not None and math.hypot(*gd) > 5.0
            now = self.a + b
            most = self.a_cap
            if not moving and d <= q.small:
                grid = np.linspace(0, self.a_cap, 60)
                most = float(np.interp(d + q.slack, hop(grid, q.j_loose * self.w_cap, q.late), grid))
            u = -e / max(d, 1e-9)
            grid = np.linspace(0, self.a_cap, 60)
            free = float(np.interp(d, hop(grid, q.j_loose * self.w_cap, q.late), grid))
            ramp = max(q.slow, min(q.ramp, (free - math.hypot(*now)) / q.late))
            if not self.was:
                self.push = self.a + b
            doubt = min(max((est["z"] - q.z0) / (q.z1 - q.z0), 0.0), 1.0)
            ramp = ramp * (1 - doubt) - 0.9 * self.w_cap * doubt
            if moving:
                u = u * 0 + (gd * K[1] / K[0] - e) / max(math.hypot(*(gd * K[1] / K[0] - e)), 1e-9)
            if (d > q.near or moving) and not self.left:
                n = math.hypot(*self.push) if self.push @ u > 0 else 0.0
                if n > most:
                    self.left = not moving
                else:
                    # the lean turns to the target's direction and grows
                    want = u * max(n + ramp * self.h, 0.0)
                    self.push = self.push + _clip(want - self.push, q.ramp * self.h) if n < 1 or self.push @ u < 0.95 * n else want
            else:
                n = math.hypot(*self.push)
                self.push = self.push * max(0.0, 1 - q.fade * self.h / max(n, 1e-9))
            self.was = held
            return _clip(self.push - b, self.a_cap)
        elif self.was:
            self.left = False
            T = q.ahead
            if path is not None or way is None and math.dist(p, self.r) > q.far:
                self._loose(t, p, v, b, way)
            self.push = np.zeros(2)
        self.was = held
        if self.rel is not None:
            tau = t - self.rel_t0
            if tau >= 0 and self.again > 0 and t >= self.look:
                self.again -= 1
                self.look = t + q.every
                self._loose(t, p, v, b, way, now=True)
                tau = 0.0
            if self.rel is None or tau > self.rel.duration:
                self.rel = None
            else:
                g = g + self._rel(tau)[0]
                gd = gd + self._rel(tau)[1]
                f = [f[n] + self._rel(tau + self.lag + n / self.omega)[2] for n in range(3)]
            if self.rel is not None and tau < 0:
                return _clip(self.rel_u, self.a_cap)
        if not held and path is None and not flown and self._lands(p, v, est):
            self.way, self.walked, self.rel = None, None, None
            self.landing = True
            return _clip(-est["level"], self.a_cap)
        self.landing = False
        u = f[2] - b - (K[0] * (p - g) + K[1] * (v - gd) + K[2] * (self.x1 + b - f[1]) + K[3] * (self.a + b - f[0]))
        return _clip(u, self.a_cap)

    def _lands(self, p, v, est):
        """Whether the ball stops within `land` of its target when the plate goes level from now on."""
        q = self.q
        off, sp = p - self.r, math.hypot(*v)
        L, f = est["level"], est["drag"]
        near = q.land + (2.0 if self.landing else 0.0)
        if f < 40.0 or sp > 200.0 or math.hypot(*off) > 40.0:
            return False
        x1, a = self.x1, self.a
        h = 0.01
        r = self.w_cap
        for _ in range(60):
            x1 = x1 + _clip(self.omega * h * (-L - x1), r * h)
            a1 = a + self.omega * h * (x1 - a)
            sp = math.hypot(*v)
            net = (a + a1) / 2 + L
            a = a1
            if sp < 5.0 and math.hypot(*net) < f:
                break
            v = v + (net - f * v / max(sp, 5.0)) * h
            off = off + v * h
        return math.hypot(*off) <= near and math.hypot(*v) < 15.0

    def _loose(self, t, p, v, b, way, now=False):
        """The quickest way back from a ball just let go: the plate's stages take `ahead` s to turn, so it begins with what they do in it."""
        q = self.q
        if now:
            r1, rd1, rdd1 = (self.r, np.zeros(2), np.zeros(2)) if way is None else way.at(t - self.way_t0)
            self.rel = rel_plan(p - r1, v - rd1, self.a + b - rdd1, q.a_loose * self.a_cap, q.j_loose * self.w_cap, self.spec.plan_v)
            self.rel_t0 = t
            return
        self.again, self.look = int(q.again), 0.0
        T, n = q.ahead, 24
        h = T / n
        dirn = self.x1 / max(math.hypot(*self.x1), 1e-9)
        best = None
        r = self.rate_at(math.hypot(*self.a), 1 / 800)
        for sign in (-1.0, 0.0, 1.0):
            x1, a, pp, vv = self.x1, self.a, p, v
            rows = [(p, v, a + b)]
            u = dirn * sign * self.a_cap if sign else self.x1
            for _ in range(n):
                x1 = x1 + _clip(self.omega * h * (u - x1), r * h)
                x1 = a + _clip(x1 - a, r / self.omega)
                a1 = a + self.omega * h * (x1 - a)
                acc = (a + a1) / 2 + b
                pp, vv, a = pp + vv * h + acc * h * h / 2, vv + acc * h, a1
                rows.append((pp, vv, a + b))
            r1, rd1, rdd1 = (self.r, np.zeros(2), np.zeros(2)) if way is None else way.at(t + T - self.way_t0)
            plan = rel_plan(pp - r1, vv - rd1, a + b - rdd1, q.a_loose * self.a_cap, q.j_loose * self.w_cap, self.spec.plan_v)
            if plan is not None and (best is None or plan.duration < best[0].duration):
                best = plan, rows, u
        if best is None:
            self.rel = None
            return
        self.rel, rows, self.rel_u = best
        self.rel_t0 = t + T
        out = []
        for i, (pp, vv, aa) in enumerate(rows):
            r1, rd1, rdd1 = (self.r, np.zeros(2), np.zeros(2)) if way is None else way.at(t + i * h - self.way_t0)
            out.append((pp - r1, vv - rd1, aa - rdd1))
        self.rel_rows, self.rel_h = [np.array(z) for z in zip(*out)], h

    def _rel(self, tau):
        if tau < 0:
            i = (tau + self.q.ahead) / self.rel_h
            j = min(max(int(i), 0), len(self.rel_rows[0]) - 2)
            w = min(max(i - j, 0.0), 1.0)
            return tuple((1 - w) * z[j] + w * z[j + 1] for z in self.rel_rows)
        return self.rel.at(tau)
