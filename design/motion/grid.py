"""Time-optimal speed profile with the budget exact at every grid point: the forward and backward passes of TOPP
(Bobrow–Dubowsky–Gibson; Shin–McKay; the scheme TOPP-RA, Pham & Pham 2018, accelerates), with the per-point admissible
accelerations computed from the budget itself. toppra's convex solver cannot take this budget (its speed-dependent ceiling and
chatter term are not linear in ṡ²; topp.py's fixed-point attempts did not converge), so the same principle is applied on the grid.

At grid point k and path speed ṡ, leg i, with x = ṡ², τ_i = a_i s̈ + b_i x + c_i (the model's torque, canonical form), the budget
    per·|τ_i| + chatter·|q′_i|ṡ ≤ min(a_max, p_max/(N|q′_i|ṡ))
is |a_i s̈ + d_i| ≤ L_i (d = b x + c, L = (ceiling − chatter|q̇|)/per), an interval for s̈. The speed cap |q′|ṡ ≤ cap is checked.
"""

from __future__ import annotations

import numpy as np

from common import Model


class Grid:
    def __init__(self, M: Model, s: np.ndarray, a, b, c, q1, cap: float):
        self.M, self.s, self.ds = M, s, s[1] - s[0]
        self.a, self.b, self.c, self.q1, self.cap = a, b, c, q1, cap

    def accel_interval(self, k: int, sd: float):
        """(lo, hi) of s̈ at grid k and speed sd (None: no acceleration is allowed there: over the speed cap or the ceiling)."""
        B, q1 = self.M.B, self.q1[k]
        qd = np.abs(q1) * sd
        if (qd > self.cap * (1 + 1e-12)).any():
            return None
        ceil = self.M.ceiling(qd)
        R = ceil - B.chatter * qd
        if (R < 0).any():
            return None
        L = R / B.per_torque
        x = sd * sd
        d = self.b[k] * x + self.c[k]
        a = self.a[k]
        lo, hi = -np.inf, np.inf
        for i in range(len(a)):
            if abs(a[i]) < 1e-12:  # no s̈ in this leg: |d| ≤ L
                if abs(d[i]) > L[i]:
                    return None
                continue
            u1, u2 = (-L[i] - d[i]) / a[i], (L[i] - d[i]) / a[i]
            lo, hi = max(lo, min(u1, u2)), min(hi, max(u1, u2))
        return (lo, hi) if lo <= hi else None

    def sd_max(self, k: int) -> float:
        """The largest ṡ at which some acceleration is allowed at k (bisection on the feasibility, which holds on [0, sd_max])."""
        hi_guess = self.cap / max(np.abs(self.q1[k]).max(), 1e-12)
        lo, hi = 0.0, hi_guess
        if self.accel_interval(k, hi) is not None:
            return hi
        for _ in range(60):
            mid = (lo + hi) / 2
            lo, hi = (mid, hi) if self.accel_interval(k, mid) is not None else (lo, mid)
        return lo


def exact_share(G: Grid, sd: np.ndarray) -> np.ndarray:
    """The budget's own share at each grid point, from the profile's ṡ and its s̈ (central difference of ṡ²/2)."""
    B = G.M.B
    x = sd * sd
    sdd = 0.5 * np.gradient(x, G.s)
    tau = G.a * sdd[:, None] + G.b * x[:, None] + G.c
    qd = np.abs(G.q1) * sd[:, None]
    return ((B.per_torque * np.abs(tau) + B.chatter * qd) / G.M.ceiling(qd)).max(axis=1)


def _fits(G: Grid, k: int, xk: float, xn: float, sgn: int) -> bool:
    """The constant acceleration of a step k → k+1 (from ṡ² = xk to xn) lies in the budget's interval at both ends."""
    a = (xn - xk) / (2 * G.ds) if sgn > 0 else (xk - xn) / (2 * G.ds)
    if sgn > 0:
        ends = [(k, xk), (k + 1, xn)]
    else:  # backward: the step is k+1 → k, decelerating from xn (at k+1) to xk (at k)
        ends = [(k, xk), (k + 1, xn)]
        a = (xk - xn) / (2 * G.ds)
    for j, x in ends:
        iv = G.accel_interval(j, np.sqrt(max(x, 0.0)))
        if iv is None or not (iv[0] - 1e-9 <= a <= iv[1] + 1e-9):
            return False
    return True


def _largest(G: Grid, k: int, xk: float, xmax: float, sgn: int) -> float:
    """The largest x in [xk, xmax] the step from xk fits (bisection; xk itself if none above it fits)."""
    if _fits(G, k, xk, xmax, sgn):
        return xmax
    lo, hi = xk, xmax
    if not _fits(G, k, xk, lo, sgn):
        return xk
    for _ in range(50):
        mid = (lo + hi) / 2
        lo, hi = (mid, hi) if _fits(G, k, xk, mid, sgn) else (lo, mid)
    return lo


def solve(M: Model, a, b, c, q1, s: np.ndarray, cap: float, rounds: int = 60):
    """ṡ on the grid (N+1,): the time-optimal forward/backward minimum, each step's constant acceleration checked against the
    budget at both of its ends (the one-sided bounds overshoot by a step). If a point still goes over the budget, its speed cap
    is lowered by the overshoot and the pass repeats. None if the path cannot be traversed from rest to rest within the budget."""
    G = Grid(M, s, a, b, c, q1, cap)
    N = len(s) - 1
    feas = np.array([G.sd_max(k) for k in range(N + 1)])
    for _ in range(rounds):
        xf = np.zeros(N + 1)
        for k in range(N):
            xf[k + 1] = _largest(G, k, xf[k], min(feas[k + 1] ** 2, xf[k] + 2 * (G.accel_interval(k, np.sqrt(xf[k])) or (0, 0))[1] * G.ds + 1e-12), +1) if G.accel_interval(k, np.sqrt(xf[k])) else xf[k]
        xb = np.zeros(N + 1)
        for k in range(N - 1, -1, -1):
            xb[k] = _largest(G, k, xb[k + 1], min(feas[k] ** 2, xb[k + 1] - 2 * min(G.accel_interval(k + 1, np.sqrt(xb[k + 1]))[0], 0.0) * G.ds + 1e-12), -1) if G.accel_interval(k + 1, np.sqrt(xb[k + 1])) else xb[k + 1]
        sd = np.sqrt(np.maximum(np.minimum(xf, xb), 0.0))
        share = exact_share(G, sd)
        viol = share > 1 + 1e-4
        if not viol.any():
            return sd, G
        feas[viol] *= np.maximum(1 - 0.5 * (share[viol] - 1), 0.5)
    return None, G


def run(M: Model, pose_of, s: np.ndarray, dt: float):
    """The time-optimal motion along pose_of(s): (T, poses, q, q̇, q̈ sampled every dt, the solver's cap, ṡ on the grid).
    Crank path from the IK on the grid (np.gradient for q′, q″: the path is smooth at 400 points), budget from common.Model."""
    from scipy.interpolate import CubicSpline  # noqa: PLC0415
    poses = np.array([pose_of(x) for x in s])
    q = np.array([M.dyn.crank_q(p) for p in poses])
    if any(v is None for v in q):
        raise ValueError("the path leaves the workspace")
    q1 = np.gradient(q, s, axis=0)
    q2 = np.gradient(q1, s, axis=0)
    a, b, c = [], [], []
    for k, p in enumerate(poses):
        m = M.dyn.model(p, q1[k])  # h quadratic in q̇: h(q̇) = x·h(q′)
        a.append(m["M"] @ q1[k]), b.append(m["M"] @ q2[k] + m["h"]), c.append(m["g"])
    a, b, c = map(np.array, (a, b, c))
    cap = min(M.B.w_max, min(M.B.a_max / M.B.chatter, np.sqrt(M.B.p_max / (M.B.ratio * M.B.chatter))))
    sd, G = solve(M, a, b, c, q1, s, cap)
    if sd is None or sd[-1] > 1e-6 or sd[0] > 1e-6 or not np.all(np.isfinite(sd)):
        raise ValueError("no rest-to-rest profile on this path within the budget")
    ds = s[1] - s[0]
    tk = np.concatenate([[0.0], np.cumsum(ds / np.maximum(0.5 * (sd[1:] + sd[:-1]), 1e-9))])
    T = float(tk[-1])
    t = np.arange(0.0, T + dt / 2, dt)
    st = np.interp(t, tk, s)  # s(t)
    sdt = np.interp(st, s, sd)  # ṡ(t)
    sddt = np.gradient(sdt, dt)  # s̈(t)
    CS = CubicSpline(s, q)
    qq, qd, qdd = CS(st), CS(st, 1) * sdt[:, None], CS(st, 2) * (sdt ** 2)[:, None] + CS(st, 1) * sddt[:, None]
    P = np.array([pose_of(x) for x in st])
    return {"T": T, "poses": P, "q": qq, "qd": qd, "qdd": qdd, "cap": cap, "sd": sd, "s_grid": s}
