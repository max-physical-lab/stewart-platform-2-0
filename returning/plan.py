"""Return's planner: a ball coming in, a target to send it to -> the strike (mm, deg, s; world mm).

The plate moves on the strike sheets (returning/limits.py) in three quintic coordinates: the tilt's
components a, b (deg) and the stroke s along the normal (mm) (catching/traj.py Path each: C², what the
host streams). A strike is
  prep    from the plan's state at t_in to (a*, b*, s_c − u·W/2), velocity (0, 0, u), by t_c − W/2
          (from rest it may hold first: the duration is a choice, DURATIONS);
  cruise  W s at u along n, tilt held (no ω × r at the contact): the ball meets it anywhere inside;
  brake   u -> 0 at A_PLAN (ramp_time), then hold BRAKE_HOLD;
  back    to the wait pose (`wait`: (a, b, s), home's (0, 0, 0) by default) in BACK s.
Candidates: contacts every DT_C along the incoming flight (returning/nbfly.py, nominal ball, no spin)
× flight times TFS × durations; returning/solve.py gives each one's plate and its σ_L. Checked on
samples of every phase (vectorized): on the sheets (`inside`), every crank within its rate (`Rates`),
|s̈| ≤ A_PLAN and the tilt's |(ä, b̈)| ≤ ALPHA, the contact ≤ R − EDGE from the plate's center, the
plate off the ball before the window by its closing over W/2 (a ball early by W/2 still meets the
cruise), the strike possible (aim's miss). Of the feasible the least σ_L; its launch is then flown
exactly with the strike's spin and checked again (the next best on failure). With none, `binding`
names the limit that stopped the candidates nearest to feasible (the largest of their usage ratios).
"""

from __future__ import annotations

import copy
from dataclasses import dataclass, field

import numpy as np

from balance.ball import Ball
from catching.oracle import A_TRACK as A_PLAN, WINDOW, path_until  # (Return's: the tracked accel)
from catching.traj import Path, quintics, ramp_time

from . import nbfly
from .limits import Sheets, geometry, rates, sheet_pose_ab
from .solve import SIGMAS, Sigmas, arrival, exact, screen, sigma, stroke
from .strike import Law, aim

DT_C = 0.004  # s between candidate contacts
K_MAX = 20  # contacts at most (evenly thinned)
TFS = np.linspace(0.3, 1.4, 12)  # s: flight times to the target
DURATIONS = (0.07, 0.1, 0.14, 0.2, 0.28)  # s: a prep from rest
T_MIN = 0.04  # s: the shortest prep (from a moving start: what is left)
ALPHA = 12000.0  # deg/s²: tilt acceleration (A_PLAN at the plate's 140 mm rim, ~210 rad/s²)
EDGE = 25.0  # mm: the contact at most the plate's radius less this from its center
BRAKE_HOLD, BACK = 0.05, 0.35  # s
S_PREP, S_BACK = 14, 8  # samples per phase
HORIZON = 1.5  # s of incoming flight looked at
LIMITS = ("strike", "edge", "tilt", "wall", "rate", "accel", "clear", "time")


@dataclass
class Strike:
    t_c: float
    tf: float
    a: Path
    b: Path
    s: Path
    phi: float
    theta: float
    u: float  # mm/s
    C: np.ndarray  # mm (world): the ball's center at the contact
    v_in: np.ndarray  # mm/s
    v_out: np.ndarray  # mm/s
    sigma_L: float  # mm
    use: dict = field(default_factory=dict)

    def pose(self, t: float, z_b: float) -> np.ndarray:
        return sheet_pose_ab(z_b, self.a.at(t), self.b.at(t), self.s.at(t))


def _q(T, start, end, n):
    """(K, n) z, v, acc of quintics over T (K,) from start (3 × (K,)) to end, sampled at n points."""
    c = quintics(T, start, end)[:, None, :]
    tau = T[:, None] * np.linspace(0, 1, n)[None, :]
    c0, c1, c2, c3, c4, c5 = (c[..., i] for i in range(6))
    z = c0 + tau * (c1 + tau * (c2 + tau * (c3 + tau * (c4 + tau * c5))))
    v = c1 + tau * (2 * c2 + tau * (3 * c3 + tau * (4 * c4 + tau * 5 * c5)))
    return tau, z, v, 2 * c2 + tau * (6 * c3 + tau * (12 * c4 + tau * 20 * c5))


class Planner:
    def __init__(self, ball: Ball, law: Law, target, center, top: float, radius: float,
                 wait: tuple[float, float, float] = (0.0, 0.0, 0.0), sig: Sigmas = SIGMAS):
        self.ball, self.law, self.T, self.sig = ball, law, np.asarray(target, float), sig
        self.center, self.top, self.radius, self.wait = np.asarray(center, float), top, radius, tuple(map(float, wait))
        self.sheets = Sheets()
        self.z_b = self.sheets.z_b
        self.rates = rates(self.z_b)
        self.cd, self.cl = nbfly.coeffs(ball)
        self.r = ball.radius * 1e3
        self.tfs = TFS  # s: the outgoing flight times screened (wall rally: its own, rally/plan.py)

    def incoming(self, t_e: float, p, v) -> tuple[np.ndarray, np.ndarray]:
        """(t (n,), (n, 6) [p mm, v mm/s]) of the flight from the estimate at t_e, every DT_C."""
        n = int(HORIZON / DT_C)
        x = nbfly.track(np.asarray(p, float) * 1e-3, np.asarray(v, float) * 1e-3, np.zeros(3), self.cd, self.cl, DT_C, n)
        return t_e + DT_C * np.arange(n + 1), x * 1e3

    def plan(self, t_in: float, start: tuple, t_e: float, p, v) -> tuple[Strike | None, dict]:
        """start: (a, b, s) Paths whose state at t_in the strike starts from (cut there: path_until)."""
        t, X = self.incoming(t_e, p, v)
        rel = X[:, :3] - self.center
        top0 = self.z_b + self.top  # the level plate top's z (pose terms) at s = 0
        band = ((t >= t_in + T_MIN + WINDOW / 2) & (np.hypot(rel[:, 0], rel[:, 1]) < self.radius)
                & (rel[:, 2] - self.r > top0 - 60) & (rel[:, 2] - self.r < top0 + 80) & (X[:, 5] < 0))
        k = np.flatnonzero(band)
        if not k.size:
            return None, {"binding": "reach", "n": 0}
        k = k[np.linspace(0, k.size - 1, min(K_MAX, k.size)).round().astype(int)]
        C, Vin, Win = X[k, :3], X[k, 3:], self._spin_in(k)
        tfs = self.tfs
        v1 = self._screen(C, tfs)  # (K, F, 3) m/s
        vin = np.broadcast_to(Vin[:, None, :] * 1e-3, v1.shape)
        win = np.broadcast_to(Win[:, None, :], v1.shape)
        st = aim(vin, win, v1, self.law, self.ball)
        th, ph = np.degrees(st["theta"]), np.degrees(st["phi"])
        a, b, u = th * np.cos(np.radians(ph)), th * np.sin(np.radians(ph)), st["u"] * 1e3
        n = st["n"]
        Cb = np.broadcast_to(C[:, None, :], v1.shape)
        s_c = stroke(Cb, n, self.ball, self.center, self.z_b, self.top)
        _, O = geometry(self.center, self.z_b, a, b, s_c, self.top)
        off = np.linalg.norm(Cb - self.r * n - O, axis=-1)
        tc = np.broadcast_to(t[k][:, None], u.shape)
        use = {"strike": np.where((st["miss"] < 1e-6) & (st["vn"] > 0) & (st["vn"] <= self.law.e_v[-1]), 0.0, np.inf),
               "edge": off / (self.radius - EDGE), "tilt": th / np.maximum(self.sheets.theta_max(ph), 1e-9)}
        cheap = np.stack([use["strike"], use["edge"], use["tilt"]], -1)
        idx = np.argwhere(cheap.max(-1) <= 1.0)  # the prep is checked only where the strike itself fits
        if not idx.size:
            lim = cheap.reshape(-1, 3)[np.argmin(cheap.max(-1))]
            return None, {"binding": LIMITS[int(np.argmax(lim))], "n": 0}
        I, J = idx[:, 0], idx[:, 1]
        sub = lambda x: x[I, J][:, None]
        sl = self._spread(C[I], vin[I, J], a[I, J], b[I, J], st["u"][I, J], v1[I, J], tfs[J], win[I, J])[:, None]
        best, ratios = self._timed(t_in, start, sub(tc), sub(a), sub(b), sub(s_c), sub(u), t, X,
                                   {k: sub(x) for k, x in use.items()}, sl)
        info = {"n": int(len(I) * ratios.shape[2]), "binding": None}
        for flat in best:
            m, _, d = np.unravel_index(flat, ratios.shape[:3])
            out = self._finish(t_in, start, tc[I[m], J[m]], C[I[m]], Vin[I[m]], tfs[J[m]], d, t, X, Win[I[m]])
            if out is not None:
                info["feasible"] = int((ratios.max(-1) <= 1).sum())
                return out, info
        info["binding"] = self.binding
        return None, info

    # The outgoing flight's hooks (the wall rally's own through its wall: rally/plan.py). SI inside, C mm, Vin mm/s.
    def _screen(self, C, tfs) -> np.ndarray:
        """(K, F, 3) m/s: v' from contacts C (K, 3) to the target after tfs (F,) (returning/solve.py screen)."""
        return screen(C * 1e-3, self.T * 1e-3, tfs, self.ball)

    def _spin_in(self, k) -> np.ndarray:
        """(K, 3) rad/s: the incoming ball's spin at the incoming flight's samples k (Return: unknown, 0)."""
        return np.zeros((len(k), 3))

    def _spread(self, C, vin, a, b, u, v1, tf, win) -> np.ndarray:
        """σ_L (mm) of screened candidates (m/s, deg; C (N, 3) mm): the drag-free arrival's slope."""
        v_arr = v1 - np.array([0.0, 0.0, 9.81]) * tf[:, None]  # drag-free arrival: the screen's slope
        return sigma(vin, win, a, b, u, v_arr, tf, self.law, self.ball, self.sig)

    def _exact(self, C, tf, Vin, Win) -> tuple[dict, np.ndarray, np.ndarray]:
        """The chosen one flown exactly (returning/solve.py exact): (strike, v' (1, 3) m/s, miss (1,) m)."""
        return exact(C[None] * 1e-3, self.T * 1e-3, np.array([tf]), Vin[None] * 1e-3, Win[None], self.ball,
                     self.law)

    def _spread1(self, C, Vin, a, b, u, v1, w1, tf, Win) -> float:
        """σ_L (mm) of the chosen one (u mm/s, v1 (1, 3) m/s, w1 its spin out): the exact arrival's slope."""
        v_arr = arrival(C[None] * 1e-3, v1, w1[None], np.array([tf]), self.ball)[0]
        return float(sigma(Vin * 1e-3, Win, a, b, u * 1e-3, v_arr, tf, self.law, self.ball, self.sig))

    def _risk(self, u, R) -> float | np.ndarray:
        """mm (added to σ_L in the ranking of the feasible): what a candidate costs beyond its σ_L. u (K, F, D) mm/s and
        the usage ratios R (K, F, D, len(LIMITS)). Return: nothing (0.0 adds exactly); the wall rally's: rally/plan.py."""
        return 0.0

    def _timed(self, t_in, start, tc, a, b, s_c, u, t, X, use, sl):
        """Every (contact, tf, duration): its usage ratios, and the feasible ones' flat indices by σ_L."""
        a0, b0, s0 = (tuple(p.at(t_in, d) for d in range(3)) for p in start)
        rest = max(abs(x) for st in (a0, b0, s0) for x in st[1:]) < 1e-9
        t1 = tc - WINDOW / 2
        durs = np.array(DURATIONS) if rest else np.array([np.nan])
        T = np.where(rest, np.minimum(durs[None, None, :], (t1 - t_in)[..., None]), (t1 - t_in)[..., None])
        K, F, D = T.shape
        ex = lambda x: np.broadcast_to(np.asarray(x, float)[..., None], (K, F, D)).reshape(-1)
        Tf, uf = T.reshape(-1), ex(u)
        sc = ex(s_c) - uf * WINDOW / 2
        tau, A, Av, Aa = _q(np.maximum(Tf, 1e-3), a0, (ex(a), 0.0, 0.0), S_PREP)
        _, B, Bv, Ba = _q(np.maximum(Tf, 1e-3), b0, (ex(b), 0.0, 0.0), S_PREP)
        _, S, Sv, Sa = _q(np.maximum(Tf, 1e-3), s0, (sc, uf, 0.0), S_PREP)
        Tb = 1.5 * np.abs(uf) / A_PLAN
        s_end = sc + uf * WINDOW + uf * Tb / 2
        # the cruise's and brake's ends, the way back: on the sheet, within the rates
        ab = np.stack([ex(a), ex(b)], -1)
        wa, wb, ws = self.wait
        _, Ra, Rav, _ = _q(np.full(Tf.shape, BACK), (ex(a), 0.0, 0.0), (wa, 0.0, 0.0), S_BACK)
        _, Rb, Rbv, _ = _q(np.full(Tf.shape, BACK), (ex(b), 0.0, 0.0), (wb, 0.0, 0.0), S_BACK)
        _, Rs, Rsv, _ = _q(np.full(Tf.shape, BACK), (s_end, 0.0, 0.0), (ws, 0.0, 0.0), S_BACK)
        pts_a = np.concatenate([A, ab[:, :1].repeat(3, 1), Ra], 1)
        pts_b = np.concatenate([B, ab[:, 1:].repeat(3, 1), Rb], 1)
        pts_s = np.concatenate([S, np.stack([sc, sc + uf * WINDOW, s_end], 1), Rs], 1)
        phi = np.degrees(np.arctan2(pts_b, pts_a))
        wall = np.where(self.sheets.inside(phi, np.hypot(pts_a, pts_b), pts_s).all(1), 0.0, 2.0)
        z = np.zeros((len(Tf), 3))
        rate = np.nanmax(np.concatenate([
            self.rates.use(A, B, S, Av, Bv, Sv),
            self.rates.use(pts_a[:, S_PREP:S_PREP + 2], pts_b[:, S_PREP:S_PREP + 2], pts_s[:, S_PREP:S_PREP + 2],
                           z[:, :2], z[:, :2], uf[:, None].repeat(2, 1)),
            self.rates.use(Ra, Rb, Rs, Rav, Rbv, Rsv)], 1), 1)
        rate = np.where(np.isfinite(rate), rate, np.inf)
        acc = np.maximum(np.abs(Sa).max(1) / A_PLAN, np.hypot(Aa, Ba).max(1) / ALPHA)
        clear = self._clear(Tf, ex(t1), tau, A, B, S, Sv, t, X)
        time_ = np.where(Tf >= T_MIN - 1e-9, T_MIN / np.maximum(Tf, 1e-9), np.inf)
        R = np.stack([ex(use["strike"]), ex(use["edge"]), ex(use["tilt"]), wall, rate, acc, clear, time_], -1)
        R = R.reshape(K, F, D, len(LIMITS))
        worst = R.max(-1)
        ok = worst <= 1.0
        self._near = (R, worst)
        risk = self._risk(uf.reshape(K, F, D), R)
        score = np.where(ok, np.broadcast_to(sl[..., None], ok.shape) + 1e-3 * worst + risk, np.inf).reshape(-1)
        order = np.argsort(score)
        order = order[np.isfinite(score[order])][:6]
        lim = R.reshape(-1, len(LIMITS))[np.argmin(worst)]
        self.binding = LIMITS[int(np.argmax(lim))]
        return order, R

    def _clear(self, Tf, t1, tau, A, B, S, Sv, t, X):
        """0 where the plate keeps off the ball through the prep (closing × W/2 ahead of it), else 2."""
        ts = (t1 - Tf)[:, None] + tau
        bp = np.stack([np.interp(ts, t, X[:, i]) for i in range(6)], -1)
        n, O = geometry(self.center, self.z_b, A, B, S, self.top)
        over = np.linalg.norm((bp[..., :3] - O) - ((bp[..., :3] - O) * n).sum(-1, keepdims=True) * n, axis=-1) < self.radius + self.r
        gap = ((bp[..., :3] - O) * n).sum(-1) - self.r
        closing = np.maximum(Sv - (bp[..., 3:] * n).sum(-1), 0.0)
        bad = over & (gap < closing * WINDOW / 2 - 1e-6) & (ts < t1[:, None] - 1e-9)
        return np.where(bad.any(1), 2.0, 0.0)

    def _finish(self, t_in, start, tc, C, Vin, tf, d, t, X, Win) -> Strike | None:
        """The chosen candidate flown exactly (the strike's spin, its lift), checked again; its paths."""
        s, v1, miss = self._exact(C, tf, Vin, Win)
        if miss[0] > 1e-3 or s["miss"][0] > 1e-6:
            return None
        th, ph = float(np.degrees(s["theta"][0])), float(np.degrees(s["phi"][0]))
        a, b, u = th * np.cos(np.radians(ph)), th * np.sin(np.radians(ph)), float(s["u"][0]) * 1e3
        s_c = float(stroke(C, s["n"][0], self.ball, self.center, self.z_b, self.top))
        one = lambda x: np.array([[x]], float)
        use = {"strike": one(0.0), "edge": one(0.0), "tilt": one(th / float(self.sheets.theta_max(ph)))}
        binding, near = self.binding, self._near
        order, R = self._timed(t_in, start, one(tc), one(a), one(b), one(s_c), one(u), t, X, use, one(0.0))
        self.binding, self._near = binding, near
        if not order.size:
            return None
        dd = int(np.unravel_index(order[0], R.shape[:3])[2])
        a0, b0, s0 = (path_until(p, t_in) for p in start)
        rest = max(abs(x) for p in (a0, b0, s0) for x in p.state[1:]) < 1e-9
        t1 = tc - WINDOW / 2
        T = min(DURATIONS[dd], t1 - t_in) if rest else t1 - t_in
        paths = []
        for p, end in ((a0, (a, 0, 0)), (b0, (b, 0, 0)), (s0, (s_c - u * WINDOW / 2, u, 0))):
            q = copy.deepcopy(p)
            if t1 - T > q.t:
                q.cruise(t1 - T)
            paths.append(q.to(t1, end).cruise(t1 + WINDOW))
        pa, pb, ps = paths
        Tb = ramp_time(u, A_PLAN)
        ps.to(ps.t + Tb, (ps.state[0] + u * Tb / 2, 0, 0)).cruise(ps.t + BRAKE_HOLD)
        t_back = ps.t
        for p, z in zip((pa, pb, ps), self.wait, strict=True):
            if p.t < t_back:
                p.cruise(t_back)
            p.to(t_back + BACK, (z, 0, 0))
        sl = self._spread1(C, Vin, a, b, u, v1, s["w"][0], tf, Win)
        return Strike(float(tc), float(tf), pa, pb, ps, ph, th, u, C, Vin, v1[0] * 1e3, sl,
                      dict(zip(LIMITS, R.reshape(-1, len(LIMITS))[order[0]].round(3).tolist())))


def warm() -> None:
    """The rate table (built once per motion space, then ~/.cache) and the kernels, off the session thread."""
    import json

    from balance.ball import BALLS
    from balance.camera import Camera
    from catching.machine import ASSETS

    from .strike import law
    cam = Camera(json.loads((ASSETS / "rig.json").read_text()))
    ball = BALLS["golf"]
    pl = Planner(ball, law(ball), cam.center + [-1000, 0, 30 + cam.plate_top], cam.center, cam.plate_top, 140.0)
    start = tuple(Path(0.0, 0.0).cruise(0.01) for _ in range(3))
    top = cam.center + [0, 0, pl.z_b + cam.plate_top + 300]
    pl.plan(0.02, start, 0.0, top, [-1500.0, 0, -1500.0])
