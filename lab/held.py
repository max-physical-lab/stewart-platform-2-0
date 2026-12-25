"""Version 2: the filter that tells held from rolling (win.WinKF), and a law of three states: led, landing, held."""
import math
from dataclasses import dataclass, replace
import numpy as np
from ruckig import ControlInterface, InputParameter
from control.balancer import Balancer, ControlSpec, _clip
from control.estimator import KFSpec
from control.pointplan import THROW_JERK, PointPlan, _solved
from control.reference import Path
from win import WinKF, WinSpec, hop


@dataclass(frozen=True)
class HoldSpec:
    near: float = 5.0  # mm: a ball held this near its target is left there
    far: float = 15.0  # mm: a ball let go farther than this from its target is led there
    land: float = 4.0  # mm: a ball that would stop this near on a plate gone level is let stop
    slack: float = 5.0  # mm: how far past its target a ball held within `small` may be let go
    small: float = 10.0  # mm
    fast: float = 3500.0  # mm/s³: the lean on a held ball grows by this at most
    slow: float = 700.0  # and by this at least
    fade: float = 600.0  # and goes again by this
    late: float = 0.12  # s from a ball's first motion until the lean falls
    z0: float = 1.5
    z1: float = 3.2
    ahead: float = 0.1  # s the plate takes to turn back
    a_back: float = 0.8  # of the cap, of the rate bound: the way back of a ball let go
    j_back: float = 1.0
    looks: float = 2  # times the way back is looked at anew
    every: float = 0.08
    pulse: float = 0.0  # mm: nearer than this a held ball is moved by growing pulses, not by a growing lean
    first: float = 150.0  # mm/s²: the first pulse
    step: float = 100.0  # and how much each is higher
    f_min: float = 40.0  # mm/s²: less drag than this stops no ball


def lead(p, v, a, to, a_max, j_max, v_max):
    """The quickest way from the state (p, v, a) to rest at `to`, both axes together."""
    best = None
    dx, dy = np.abs(to - p) + 1e-3
    for split in (min(max(math.degrees(math.atan2(dy, dx)), 8.0), 82.0), 25.0, 45.0, 65.0):
        part = np.array([math.cos(math.radians(split)), math.sin(math.radians(split))])
        inp = InputParameter(2)
        inp.current_velocity, inp.current_acceleration, inp.target_position = v, a, to - p
        inp.max_velocity, inp.max_acceleration, inp.max_jerk = v_max * part, a_max * part, j_max * part
        t = _solved(inp)
        if t is not None and (best is None or t.duration < best.duration):
            best = PointPlan(t, p, np.eye(2), to)
    return best


def launch(p, v, a, past, vel, a_max):
    """The way of a ball already rolling (p, v, a) through `past` at `vel`."""
    speed = math.hypot(*vel)
    u = vel / speed
    inp = InputParameter(1)
    inp.control_interface = ControlInterface.Velocity
    inp.current_velocity, inp.current_acceleration = [float(u @ v)], [float(u @ a)]
    inp.target_velocity, inp.max_acceleration, inp.max_jerk = [speed], [a_max], [THROW_JERK]
    if (traj := _solved(inp)) is None:
        return None
    n = float(u @ (past - p))
    left = n - traj.at_time(traj.duration)[0][0]
    return PointPlan(traj, p, u[None], p + n * u, on=max(left / speed, 0.0))


class Back:
    """A way that begins with what the plate does anyway for `T` s (rows of p, v, a, `h` apart), then a plan."""

    thrown = False

    def __init__(self, rows, h, plan, target):
        self.rows, self.h, self.plan, self.target = rows, h, plan, target
        self.T = h * (len(rows[0]) - 1)
        self.duration = self.T + plan.duration

    def at(self, tau):
        if tau >= self.T:
            return self.plan.at(tau - self.T)
        i = max(tau / self.h, 0.0)
        j = min(int(i), len(self.rows[0]) - 2)
        w = i - j
        return tuple((1 - w) * z[j] + w * z[j + 1] for z in self.rows)


class Held(Balancer):
    def __init__(self, *a, hold=HoldSpec(), **kw):
        self.q = hold
        super().__init__(*a, **kw)

    def shape(self, omega, w_cap):
        super().shape(omega, w_cap)
        self.grid = np.linspace(0, self.a_cap, 80)
        self.hops = hop(self.grid, self.q.j_back * self.w_cap, self.q.late)

    def reset(self, t=None):
        super().reset(t)
        self.was = False  # the ball was held at the last tick
        self.lean = np.zeros(2)  # mm/s²: the net pull on it
        self.left, self.asked = False, None
        self.back, self.back_t0 = None, 0.0  # path: the way back to it
        self.looks, self.look = 0, 0.0
        self.landing = False
        self.dt = 0.0
        self.rush = None  # (until, u)
        self.peak, self.rising = None, True

    def __call__(self, t, est):
        self.dt = 0.0 if self.t is None else max(t - self.t, 0.0)
        if not est["ok"]:
            self.was, self.back, self.rush, self.landing = False, None, None, False
        return super().__call__(t, est)

    def _want(self, t, est):
        path = self.path
        if self.asked is None or not np.array_equal(self.asked, self.r):
            self.asked, self.left, self.peak = self.r.copy(), False, None
        if est["held"]:
            u = self._held(t, est, path)
            self.was = True
            return u
        if self.was:
            self.was, self.left = False, False
            self._let_go(t, est, path)
        self._way(t, est)
        return self._rolls(t, est, path)

    # --- held ---
    def _held(self, t, est, path):
        q, b, p = self.q, est["bias"], est["pos"]
        if not self.was:
            self.lean, self.peak = self.a + b, None
        self.back = self.rush = None
        self.landing = False
        if path is None:
            self.way, self.walked, self.way_due = None, None, True
            e, gd = p - self.r, np.zeros(2)
            if self.thrown is not None:
                e = -self.thrown / math.hypot(*self.thrown) * 1e3
        else:
            g, gd = path.at(t - self.way_t0)[:2]
            e = p - g - gd * self.K[1] / self.K[0]
        d = math.hypot(*e)
        n = math.hypot(*self.lean)
        moves = path is not None and math.hypot(*gd) > 5.0 or self.thrown is not None
        if self.left or d <= q.near and not moves:
            self.lean = self.lean * max(0.0, 1 - q.fade * self.dt / max(n, 1e-9))
        else:
            free = float(np.interp(d, self.hops, self.grid))
            rate = max(q.slow, min(q.fast, (free - n) / q.late))
            doubt = min(max((est["z"] - q.z0) / (q.z1 - q.z0), 0.0), 1.0)
            rate = rate * (1 - doubt) - self.w_cap * doubt
            u = -e / d
            on = float(self.lean @ u)
            if d < q.pulse and not moves:
                self.lean = self._pulse(u, on, n, est)
                return _clip(self.lean - b, self.a_cap)
            if on < 0.95 * n:  # (another direction: it turns there first)
                self.lean = self.lean + _clip(u * max(on, 0.0) - self.lean, q.fast * self.dt)
            else:
                self.lean = u * min(max(n + rate * self.dt, 0.0), self.a_cap)
            if d <= q.small and not moves and n > float(np.interp(d + q.slack, self.hops, self.grid)):
                self.left = True
        return _clip(self.lean - b, self.a_cap)

    def _pulse(self, u, on, n, est):
        q = self.q
        if self.peak is None:
            self.peak, self.rising = max(q.first, 0.0), True
        if self.rising and on >= self.peak:
            self.rising = False
        if not self.rising and n <= 20.0:
            self.rising, self.peak = True, min(self.peak + q.step, self.a_cap)
        doubt = est["z"] > q.z1
        if self.rising and not doubt:
            return u * (max(on, 0.0) + q.fast * self.dt)
        return self.lean * max(0.0, 1 - self.w_cap * self.dt / max(n, 1e-9))

    # --- let go ---
    def _let_go(self, t, est, path):
        p, v, b = est["pos"], est["vel"], est["bias"]
        self.way_due = False
        if path is None and self.thrown is not None:
            self.way, self.way_t0, self.walked, self.thrown = launch(p, v, self.a + b, self.r, self.thrown, self.a_cap), t, None, None
        elif path is not None or math.dist(p, self.r) > self.q.far:
            back, self.rush = self._turn(t, p, v, b, path)
            self._lead_back(t, back, path)
            self.looks, self.look = int(self.q.looks), t + self.q.ahead

    def _lead_back(self, t, back, path):
        if path is None:
            self.way, self.way_t0, self.walked = back, t, None
        else:
            self.back, self.back_t0 = back, t

    def _goal3(self, t, path):
        return (self.r, np.zeros(2), np.zeros(2)) if path is None else path.at(t - self.way_t0)

    def _bounds(self):
        return self.q.a_back * self.a_cap, self.q.j_back * self.w_cap, self.spec.plan_v

    def _turn(self, t, p, v, b, path):
        """The quickest way back, with what the plate's two stages do in the first `ahead` s under the tilt that serves it best."""
        q, n = self.q, 20
        h = q.ahead / n
        r = self.rate_at(math.hypot(*self.a), 1 / 800)
        dirn = self.x1 / max(math.hypot(*self.x1), 1e-9)
        g1, gd1, gdd1 = self._goal3(t + q.ahead, path)
        best = None
        for sign in (-1.0, 0.0, 1.0):
            u = sign * self.a_cap * dirn if sign else self.x1.copy()
            x1, a, pp, vv = self.x1, self.a, p, v
            rows = [(p, v, a + b)]
            for _ in range(n):
                x1 = x1 + _clip(self.omega * h * (u - x1), r * h)
                x1 = a + _clip(x1 - a, r / self.omega)
                a1 = a + self.omega * h * (x1 - a)
                acc = (a + a1) / 2 + b
                pp, vv, a = pp + vv * h + acc * h * h / 2, vv + acc * h, a1
                rows.append((pp, vv, a + b))
            plan = lead(pp - g1, vv - gd1, a + b - gdd1, np.zeros(2), *self._bounds())
            if plan is not None and (best is None or plan.duration < best[0].duration):
                best = plan, rows, u
        if best is None:
            return None, None
        plan, rows, u = best
        out = []
        for i, (pp, vv, aa) in enumerate(rows):
            g, gd, gdd = self._goal3(t + i * h, path)
            out.append((pp - g, vv - gd, aa - gdd) if path is not None else (pp, vv, aa))
        if path is None:
            plan = PointPlan(plan._traj, plan._start + self.r, np.eye(2), self.r)
        return Back([np.array(z) for z in zip(*out)], h, plan, self.r), (t + q.ahead, u)

    def _look_again(self, t, est, path):
        p, v, a = est["pos"], est["vel"], self.a + est["bias"]
        if path is None:
            plan = lead(p, v, a, self.r, *self._bounds())
        else:
            g, gd, gdd = path.at(t - self.way_t0)
            plan = lead(p - g, v - gd, a - gdd, np.zeros(2), *self._bounds())
        if plan is not None:
            self._lead_back(t, plan, path)

    # --- rolls ---
    def _rolls(self, t, est, path):
        K, b, p, v = self.K, est["bias"], est["pos"], est["vel"]
        if self.rush is not None:
            if t < self.rush[0]:
                return _clip(self.rush[1], self.a_cap)
            self.rush = None
        if self.looks > 0 and t >= self.look and (isinstance(self.way, (Back, PointPlan)) and path is None or self.back is not None):
            self.looks, self.look = self.looks - 1, t + self.q.every
            self._look_again(t, est, path)
        if path is None and self.way is None or isinstance(self.way, (Back, PointPlan)) and self.landing:
            if self._lands(p, v, est):
                self.landing, self.way, self.walked = True, None, None
                return _clip(-est["level"], self.a_cap)
        self.landing = False
        g, gd, f = self.r, np.zeros(2), [np.zeros(2)] * 3
        if (way := self.way) is not None:
            tau = t - self.way_t0
            g, gd = way.at(tau)[:2]
            f = [way.at(tau + self.lag + n / self.omega)[2] for n in range(3)]
        if self.back is not None:
            tau = t - self.back_t0
            if tau > self.back.duration:
                self.back = None
            else:
                g1, gd1 = self.back.at(tau)[:2]
                g, gd = g + g1, gd + gd1
                f = [f[n] + self.back.at(tau + self.lag + n / self.omega)[2] for n in range(3)]
        u = f[2] - b - (K[0] * (p - g) + K[1] * (v - gd) + K[2] * (self.x1 + b - f[1]) + K[3] * (self.a + b - f[0]))
        return _clip(u, self.a_cap)

    def _lands(self, p, v, est):
        """Whether the ball stops within `land` of its target when the plate goes level from now on."""
        q = self.q
        off, L, f = p - self.r, est["level"], est["drag"]
        near = q.land + (2.0 if self.landing else 0.0)
        if f < q.f_min or math.hypot(*v) > 200.0 or math.hypot(*off) > 40.0:
            return False
        x1, a, h = self.x1, self.a, 0.01
        for _ in range(60):
            x1 = x1 + _clip(self.omega * h * (-L - x1), self.w_cap * h)
            a1 = a + self.omega * h * (x1 - a)
            sp, net = math.hypot(*v), (a + a1) / 2 + L
            a = a1
            if sp < 5.0 and math.hypot(*net) < f:
                break
            v = v + (net - f * v / max(sp, 5.0)) * h
            off = off + v * h
        return math.hypot(*off) <= near and math.hypot(*v) < 15.0


class ResetKF(WinKF):
    """The present filter, whose bias is put back to a rolling ball's when a held one is let go (and to the level's when it is caught near its target)."""

    def state(self):
        st = super(WinKF, self).state()
        return {**st, "held": self.held, "z": 0.0, "level": self.th[:2].copy(), "drag": float(self.th[2])} if st["ok"] else st


def make(k, M, spec, kf, w, q):
    return Held(k, M["c"], M["cone"], spec, lag=M["lag"], hold=q), lambda: WinKF(k, kf, w)
