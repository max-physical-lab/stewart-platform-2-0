"""Prototype laws for a ball that friction holds. Names: `wait[:k=v,…]`, …"""
import math
from collections import deque
from dataclasses import dataclass, replace
import numpy as np
from bisect import bisect_right
from control import kfkernel
from control.balancer import Balancer, ControlSpec, _clip, at_rest
from control.estimator import _TIME, BallKF, KFSpec
from control.pointplan import PointPlan, _solved
from control.reference import Path
from ruckig import InputParameter


# --- the filter: two models of the ball, rolling and held (interacting multiple models) ---------------------------------------------------------
@dataclass(frozen=True)
class Held:
    creep: float = 3.0  # mm/√s: how far a held ball gives
    t_hold: float = 0.3  # s: a rolling ball is held about this often
    t_free: float = 0.3  # s: and a held one let go
    b_new: float = 150.0  # mm/s²: how far the bias of a ball let go is from the one it had when it was caught
    b_grow: float = 0.0


class TwoKF(BallKF):
    """BallKF, and beside it the ball that does not roll: p stays, v is 0, the bias (what acts on it when it rolls) is not to be seen and stays as it was."""

    def __init__(self, k, spec=KFSpec(), h=Held()):
        super().__init__(k, spec)
        self.h = h
        self.mu = 0.5  # that it is held
        self.s = None  # (t, x (2,3), P (3,3)) held
        # what a rolling ball tells of the plate and of itself: level (2,) and resistance: b = d − f·v/|v|
        self.th, self.C = np.array([0.0, 0.0, 100.0]), np.diag([150.0**2, 150.0**2, 100.0**2])

    def restart(self):
        super().restart()
        self.s, self.mu = None, 0.5

    def _correct(self, t_meas, xy):
        s, hd = self.spec, self.h
        hist = list(self.hist)
        i = bisect_right(hist, t_meas, key=_TIME) - 1
        i = i if i >= 0 else None
        if i is None and self.x is not None:
            return
        self.seen = max(self.seen, t_meas)
        self._noise(t_meas, xy)
        a = hist[i][3] if i is not None else np.zeros(2)
        r = self._noise_var()
        r_true = max(self.r, 0.05**2)
        if self.x is None or i is None or hist[i][1] is None:
            x = np.column_stack([xy, np.zeros(2), np.zeros(2)])
            P = np.diag([s.meas_mm**2, s.v0**2, s.b0**2])
            self.s = (t_meas, x.copy(), np.diag([s.meas_mm**2, 0.0, s.b0**2]))
            self.mu = 0.5
        else:
            t0, x, P, _ = hist[i]
            x, P = self._step(x, P, a, t_meas - t0) if t_meas > t0 else (x, P)
            ts, xs, Ps = self.s
            dt = max(t_meas - ts, 0.0)
            Ps = Ps.copy()
            Ps[0, 0] += hd.creep**2 * dt
            Ps[2, 2] = min(Ps[2, 2] + hd.b_grow**2 * dt, s.b0**2)
            # mix
            out, back = min(dt / hd.t_free, 0.5), min(dt / hd.t_hold, 0.5)  # held -> rolls, rolls -> held
            m = self.mu
            cs, cr = m * (1 - out) + (1 - m) * back, m * out + (1 - m) * (1 - back)
            ws, wr = m * (1 - out) / cs, m * out / cr  # of the held one in each
            Prs = Ps.copy()
            Prs[2, 2] = max(Prs[2, 2], hd.b_new**2)
            xr, Pr = _mixed(wr, xs, Prs, x, P)
            xh, Ph = _mixed(ws, xs, Ps, x, P)
            xh[:, 1] = 0.0
            Ph[1, :] = Ph[:, 1] = 0.0
            # correct
            lr = _likely(xy - xr[:, 0], Pr[0, 0] + r_true)
            ls = _likely(xy - xh[:, 0], Ph[0, 0] + r_true)
            self.mu = min(max(ls * cs / (ls * cs + lr * cr + 1e-300), 1e-4), 1 - 1e-4)
            K = Pr[:, 0] / (Pr[0, 0] + r)
            x = self._bounded(xr + np.outer(xy - xr[:, 0], K))
            P = Pr - np.outer(K, Pr[0, :])
            Kh = Ph[:, 0] / (Ph[0, 0] + r)
            Kh[1:] = 0.0  # (its bias is not to be seen)
            xh = xh + np.outer(xy - xh[:, 0], Kh)
            Ph = Ph.copy()
            Ph[0, 0] *= 1 - Kh[0]
            Ph[0, 2] = Ph[2, 0] = 0.0
            self.s = (t_meas, xh, Ph)
            self._told(x, dt)
        later = hist[i + 1 :] if i is not None else hist
        ts, aa = [t_meas, *(h[0] for h in later)], [a, *(h[3] for h in later)]
        m = len(ts)
        X, PP = np.empty((m + 1, 2, 3)), np.empty((m + 1, 3, 3))
        X[0], PP[0] = x, P
        kfkernel.replay(np.array([*ts, self.t]), np.array(aa), s.accel**2, s.bias_walk**2, X, PP)
        new = hist[: i + 1] if i is not None else []
        new.extend(zip(ts, X[:m], PP[:m], aa, strict=True))
        self.x, self.P, self.hist = X[m], PP[m], deque(new)

    def _told(self, x, dt):
        v = math.hypot(x[0, 1], x[1, 1])
        if self.mu > 0.1 or v < 40.0 or dt <= 0:
            return
        u = x[:, 1] / v
        self.C[2, 2] += 30.0**2 * dt
        self.C[0, 0] += 5.0**2 * dt
        self.C[1, 1] += 5.0**2 * dt
        for ax in range(2):
            H = np.array([ax == 0, ax == 1, -u[ax]], float)
            S = H @ self.C @ H + 150.0**2 * 0.1 / dt
            K = self.C @ H / S
            self.th = self.th + K * (x[ax, 2] - H @ self.th)
            self.C = self.C - np.outer(K, H @ self.C)
        self.th[2] = max(self.th[2], 0.0)

    def state(self):
        st = super().state()
        if not st["ok"]:
            return st
        m = self.mu
        _, xs, _ = self.s
        return {**st, "pos": (1 - m) * st["pos"] + m * xs[:, 0], "vel": (1 - m) * st["vel"], "bias": (1 - m) * st["bias"] + m * xs[:, 2],
                "held": m, "level": self.th[:2].copy(), "drag": float(self.th[2]), "roll": (self.x[:, 0].copy(), self.x[:, 1].copy(), self.x[:, 2].copy())}


def _mixed(w, xa, Pa, xb, Pb):
    """The mixture of (xa, Pa) with weight w and (xb, Pb): mean, covariance (both axes share it: the spread is the axes' mean)."""
    x = w * xa + (1 - w) * xb
    da, db = xa - x, xb - x
    P = w * (Pa + (da.T @ da) / 2) + (1 - w) * (Pb + (db.T @ db) / 2)
    return x, P


def _likely(d, S):
    return math.exp(-0.5 * float(d @ d) / S) / S


# --- the law ---------------------------------------------------------------------------------------------------------------------------------
def stop_mm(a, J, late):
    """How far a ball let go under the net pull a rolls until it can be at rest: `late` s until the plate begins to turn back, then at the rate J."""
    v0, x0 = a * late, a * late * late / 2
    t = (a + np.sqrt(a * a + 2 * J * v0)) / J
    return x0 + v0 * t + a * t * t / 2 - J * t**3 / 6


def onward2(p, v, a, to, a_max, j_max, v_max):
    """The quickest way to rest at `to` from the state (p, v, a), in both axes."""
    p, v, a, to = (np.asarray(z, float) for z in (p, v, a, to))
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


@dataclass(frozen=True)
class WaitSpec:
    near: float = 5.0  # mm: a ball held this near its target is left there
    far: float = 10.0  # mm: one farther is taken loose whatever it takes; between, only by a lean it can be stopped from
    ramp: float = 2500.0  # mm/s³: how the lean on a held ball grows
    late: float = 0.08  # s from a ball's first motion to the plate's
    back: float = 300.0  # mm/s³: the plate of a ball at rest goes back to level at this rate
    j_loose: float = 0.75  # of the rate bound: the jerk of the way a ball takes once it is loose
    a_loose: float = 0.7
    on: float = 0.8  # held is held from here
    off: float = 0.4  # until here


class Wait(Balancer):
    """The ball moves along ways; between them the plate stands still. A held ball: the way waits, the lean grows until it lets go, and the way to the target
    starts anew from there, with the lean it has."""

    def __init__(self, *a, wait=WaitSpec(), **kw):
        self.w8 = wait
        super().__init__(*a, **kw)

    def reset(self, t=None):
        super().reset(t)
        self.held = False
        self.lean = 0.0  # mm/s² on the held ball toward its target
        self.left = False  # tried in vain: left where it is
        self.given = None  # the target it was tried for
        self.log = []

    def _want(self, t, est):
        w = self.w8
        dt = self.h_prev or 1 / 800
        was = self.held
        self.held = est["held"] > (w.off if was else w.on)
        path = self.path
        goal = self.r if path is None else path.at(t - self.way_t0)[0]
        e = est["pos"] - goal
        d = math.hypot(e[0], e[1])
        level = -est["level"]
        if self.given is None or not np.array_equal(self.given, self.r):
            self.given, self.left = self.r.copy(), False
        if self.held and self.thrown is None and not (self.way is not None and self.way.thrown):
            if not was:
                u0 = -e / max(d, 1e-9)
                self.lean = max(0.0, float((self.a - level) @ u0))
            if path is None:
                self.way, self.walked, self.way_due = None, None, True
            most = self.a_cap
            if d <= w.far and path is None:
                grid = np.linspace(0, self.a_cap, 60)
                most = float(np.interp(d + w.near, stop_mm(grid, w.j_loose * self.w_cap, w.late), grid))
            if d <= w.near or self.left:
                self.lean = 0.0
                step = level - self.x1
                return self.x1 + _clip(step, w.back / self.omega)  # (x1 moves ω·h of it a tick: `back` a second)
            self.lean = min(self.lean + w.ramp * dt, most)
            if self.lean >= most and d <= w.far:
                self.left = True
            return _clip(level - self.lean * e / d, self.a_cap)
        if was and not self.held:
            self.left = False
            if path is None and self.thrown is None:
                p, v, b = est["roll"]
                self.way = onward2(p, v, self.a + b, self.r, w.a_loose * self.a_cap, w.j_loose * self.w_cap, self.spec.plan_v) if d > w.near else None
                self.way_t0, self.walked, self.way_due = t, None, False
        return super()._want(t, est)


def make(name, k, M):
    head, _, text = name.partition(":")
    o = {q.split("=")[0]: float(q.split("=")[1]) for q in text.split(",") if q}
    pick = lambda c: {n: v for n, v in o.items() if n in c.__dataclass_fields__}
    spec, kf, hd, w = replace(ControlSpec(), **pick(ControlSpec)), replace(KFSpec(), **pick(KFSpec)), replace(Held(), **pick(Held)), replace(WaitSpec(), **pick(WaitSpec))
    if head == "wait":
        return Wait(k, M["c"], M["cone"], spec, lag=M["lag"], wait=w), lambda: TwoKF(k, kf, hd)
    if head == "two":  # the filter alone, under the law there is
        return Balancer(k, M["c"], M["cone"], spec, lag=M["lag"]), lambda: TwoKF(k, kf, hd)
    if head in ("rest", "restd"):
        import dist, gov, rest
        from win import WinSpec
        for n in o:
            assert any(n in c.__dataclass_fields__ for c in (ControlSpec, KFSpec, gov.GovSpec, rest.RestSpec, dist.DistSpec, WinSpec)), n
        g, w = replace(gov.GovSpec(), **pick(gov.GovSpec)), replace(WinSpec(), **pick(WinSpec))
        law = rest.Rest(k, M["c"], M["cone"], spec, lag=M["lag"], gov=g, rs=replace(rest.RestSpec(), **pick(rest.RestSpec)))
        if head == "rest":
            return law, lambda: gov.GovKF(k, kf, w, g.back)
        return law, lambda: dist.DistKF(k, kf, w, replace(dist.DistSpec(), **pick(dist.DistSpec)))
    if head == "land":
        import land
        for n in o:
            assert any(n in c.__dataclass_fields__ for c in (ControlSpec, KFSpec, land.LandSpec)), n
        return land.Land(k, M["c"], M["cone"], spec, lag=M["lag"], g=replace(land.LandSpec(), **pick(land.LandSpec))), lambda: BallKF(k, kf)
    if head == "slip":
        import roll, slip
        for n in o:
            assert any(n in c.__dataclass_fields__ for c in (ControlSpec, slip.SlipSpec, roll.RollSpec)), n
        spec = spec if "rest" in o else replace(spec, rest=0.0)
        return slip.Slip(k, M["c"], M["cone"], spec, lag=M["lag"], g=replace(slip.SlipSpec(), **pick(slip.SlipSpec))), lambda: slip.RollKF(k, pick(roll.RollSpec))
    if head == "calm":
        import calm
        for n in o:
            assert any(n in c.__dataclass_fields__ for c in (ControlSpec, KFSpec, calm.CalmSpec)), n
        return calm.Calm(k, M["c"], M["cone"], spec, lag=M["lag"], g=replace(calm.CalmSpec(), **pick(calm.CalmSpec))), lambda: BallKF(k, kf)
    if head == "conf":
        import conf
        for n in o:
            assert any(n in c.__dataclass_fields__ for c in (ControlSpec, KFSpec, conf.ConfSpec, conf.LeanSpec)), n
        q = replace(conf.ConfSpec(), **pick(conf.ConfSpec))
        return conf.Conf(k, M["c"], M["cone"], spec, lag=M["lag"], g=replace(conf.LeanSpec(), **pick(conf.LeanSpec))), lambda: conf.ConfKF(k, kf, q)
    if head == "dist":
        import dist
        from win import WinSpec
        for n in o:
            assert any(n in c.__dataclass_fields__ for c in (ControlSpec, KFSpec, dist.StepSpec, dist.DistSpec, WinSpec)), n
        q = replace(dist.DistSpec(), **pick(dist.DistSpec))
        return dist.Dist(k, M["c"], M["cone"], spec, lag=M["lag"], q=replace(dist.StepSpec(), **pick(dist.StepSpec))), lambda: dist.DistKF(k, kf, replace(WinSpec(), **pick(WinSpec)), q)
    if head == "gov":
        import gov
        from win import WinSpec
        for n in o:
            assert any(n in c.__dataclass_fields__ for c in (ControlSpec, KFSpec, gov.GovSpec, WinSpec)), n
        g = replace(gov.GovSpec(), **pick(gov.GovSpec))
        return gov.Gov(k, M["c"], M["cone"], spec, lag=M["lag"], gov=g), lambda: gov.GovKF(k, kf, replace(WinSpec(), **pick(WinSpec)), g.back)
    if head == "reset":
        import held
        from win import WinSpec
        return Balancer(k, M["c"], M["cone"], spec, lag=M["lag"]), lambda: held.ResetKF(k, kf, replace(WinSpec(), **pick(WinSpec)))
    if head == "held":
        import held
        from win import WinSpec
        for n in o:
            assert any(n in c.__dataclass_fields__ for c in (ControlSpec, KFSpec, held.HoldSpec, WinSpec)), n
        return held.make(k, M, spec, kf, replace(WinSpec(), **pick(WinSpec)), replace(held.HoldSpec(), **pick(held.HoldSpec)))
    if head == "catch":
        from win import Catch, CatchSpec, WinKF, WinSpec
        return Catch(k, M["c"], M["cone"], spec, lag=M["lag"], catch=replace(CatchSpec(), **pick(CatchSpec))), lambda: WinKF(k, kf, replace(WinSpec(), **pick(WinSpec)))
    raise SystemExit(name)
