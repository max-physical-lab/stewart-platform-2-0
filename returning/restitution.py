"""The ball's restitution, learned online from the contacts the camera sees (mm, s; world).

The law (returning/law.json) is the nominal ball's; a real one's e differs ball to ball (the Monte Carlo's
truth: ×U(0.95, 1.05)), and the strike's landing error along the shot follows it (r 0.7, docs/return.md
§5). Model: e = κ·law.e(v_n), κ one number for the ball in play, prior N(1, PRIOR²) (the law's own spread:
solve.py Sigmas.e). Every contact the camera brackets measures κ (`measure`):
- the frames around it (the flight filter's 3-D points and their covariances, host/flight.py) are split
  at the contact into a ballistic arc before and one after, each fitted by weighted least squares
  (p0, v0; gravity and the drag of v0 known), the split time t* the one whose two arcs meet best (a 2 ms
  grid, then 0.25 ms around its best);
- the plate there (`plate(t)` -> its normal n, speed u along it, and the kind of contact):
  κ_obs = (v_out − u·n)·n / (−(v_in − u·n)·n · law.e(v_n)); its variance = the two fits' + what the plate's
  speed is not known to (SIG_U: the drives' tracking, solve.py Sigmas.u) and the contact time's error
  (SIG_TS × the plate's acceleration, the arcs' gravity) do to it, law.e's slope in v_n included (finite
  differences of κ_obs itself).
Refused (no update, `rejected` says why): fewer than MIN_FRAMES on a side, arcs that do not meet within
GAP, an approach under VN_MIN, a rebound not leaving the plate at ≥ OUT_MIN of the law's, κ_obs outside
K_RANGE, or an innovation past GATE (χ², 1 dof) against the current estimate: a rim hit, a double contact,
a bounce the filter made up.

The update (`update`) keeps one statistical estimate per contact kind ("strike": the plate moving, as the
law was measured against the drives' hold under impact; "passive": a bounce off the waiting plate, slower
and against a plate that gives differently: golf read 3.6 % low, docs/return.md §5.2): each kind's mean of
κ_obs by their fit variances, which averages down, plus a BIAS² of its own that does not (the kind's
systematic error against the strike's κ); the kinds and the prior combine by inverse variance. Each new
throw (`new_throw`) adds Q² to the statistical part (the same ball may have changed: a scuff, a crack);
`reset` forgets the ball (another ball in play). `law()` is the law scaled by the mean, `sd` the
planner's Sigmas.e.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

import numpy as np

from .strike import Law

PRIOR = 0.025  # κ's prior σ (= solve.py Sigmas.e)
SPAN = 0.1  # s of frames on each side of a contact
MIN_FRAMES = 4
VN_MIN = 500.0  # mm/s
OUT_MIN = 0.3  # the rebound's normal speed at least this of the law's (a ball leaving the plate)
GAP = 6.0  # mm: the two arcs' positions at t* (each fit's own error is ~1 mm)
K_RANGE = (0.75, 1.25)  # κ_obs plausible: ×U(0.95, 1.05) balls, with room for the fits' error
GATE = 9.0  # χ² of the innovation (3 σ)
SIG_U = 20.0  # mm/s: the plate's normal speed against its plan's (solve.py Sigmas.u)
SIG_TS = 5e-4  # s: the contact's time (the arcs' ~1 mm over a ~5 m/s change: 0.2 ms; the 0.25 ms grid)
BIAS = {"strike": 0.01, "passive": 0.035}  # κ's systematic error per kind (strikes read 1.5 % apart at a fit σ of
# 0.8 %; passive bounces 3.6 % low on golf): never averaged down
Q = 0.005  # per throw: the statistical part's process noise
G = np.array([0.0, 0.0, -9810.0])


def _arc(t, z, W, t0, c, iters=2):
    """(x [p0, v0] at t0, its covariance) of frames (t, z (n, 3), W (n, 3, 3) inverse covariances)."""
    tau = t - t0
    H = np.zeros((len(t), 3, 6))
    H[:, :, :3] = np.eye(3)
    H[:, :, 3:] = tau[:, None, None] * np.eye(3)
    HW = np.einsum("nki,nkl->nil", H, W)
    C = np.linalg.inv(np.einsum("nil,nlj->ij", HW, H))
    v = None
    x = np.zeros(6)
    for _ in range(iters):  # drag: of the first fit's v0, then of the second's
        acc = G if v is None else G - c * np.linalg.norm(v) * v
        x = C @ np.einsum("nil,nl->i", HW, z - 0.5 * tau[:, None] ** 2 * acc)
        v = x[3:]
    return x, C


@dataclass
class Restitution:
    law0: Law
    c: float = 0.0  # drag 1/mm (host/flight.py Flight.c)
    mean: float = 1.0
    sd: float = PRIOR
    n: int = 0  # contacts used
    rejected: dict = field(default_factory=dict)
    kinds: dict = field(default_factory=dict)  # kind -> [Σw, Σw·κ] of its measurements (statistical)
    last: dict | None = None

    def law(self) -> Law:
        return replace(self.law0, e_val=tuple(self.mean * np.asarray(self.law0.e_val)), source=f"{self.law0.source}·κ")

    def reset(self) -> None:
        self.mean, self.sd, self.n, self.kinds, self.last = 1.0, PRIOR, 0, {}, None

    def new_throw(self) -> None:
        for s in self.kinds.values():
            w = 1 / (1 / s[0] + Q * Q)
            s[1], s[0] = s[1] * w / s[0], w
        self._combine()

    def _combine(self) -> None:
        w, wk = 1 / PRIOR ** 2, 1 / PRIOR ** 2
        for kind, (sw, swk) in self.kinds.items():
            v = 1 / sw + BIAS[kind] ** 2
            w, wk = w + 1 / v, wk + swk / sw / v
        self.mean, self.sd = float(wk / w), float(np.sqrt(1 / w))

    def _no(self, why: str) -> None:
        self.rejected[why] = self.rejected.get(why, 0) + 1

    def measure(self, t, z, R, t_b: float, plate) -> dict | None:
        """Frames (t (n,), z (n, 3), R (n, 3, 3)) around a contact the filter saw near t_b; plate(t) -> (n, u mm/s,
        kind). The measurement {kappa, var, kind, …} or None (`rejected` counts why)."""
        t, z, R = np.asarray(t, float), np.asarray(z, float), np.asarray(R, float)
        keep = np.abs(t - t_b) < SPAN + 0.03
        t, z, W = t[keep], z[keep], np.linalg.inv(R[keep])

        def fit(ts, iters):
            bi, ai = t < ts, t > ts
            if bi.sum() < MIN_FRAMES or ai.sum() < MIN_FRAMES:
                return None
            xb, Cb = _arc(t[bi], z[bi], W[bi], ts, self.c, iters)
            xa, Ca = _arc(t[ai], z[ai], W[ai], ts, self.c, iters)
            return float(np.linalg.norm(xb[:3] - xa[:3])), ts, xb, Cb, xa, Ca

        def best(grid, iters):
            fits = [f for f in (fit(ts, iters) for ts in grid) if f is not None]
            return min(fits, key=lambda f: f[0]) if fits else None

        b = best(np.arange(t_b - 0.03, t_b + 0.006, 2e-3), 1)
        b = b and best(np.arange(b[1] - 2e-3, b[1] + 2.1e-3, 2.5e-4), 2)
        if b is None:
            self._no("frames")
            return None
        gap, ts, xb, Cb, xa, Ca = b
        if gap > GAP:
            self._no("gap")
            return None

        def kappa(du=0.0, dt=0.0):
            n, u, _ = plate(ts + dt)
            n = np.asarray(n, float)
            u = u + du
            vi, vo = xb[3:] + G * dt, xa[3:] + G * dt
            vn = -float((vi - u * n) @ n)
            e0 = float(self.law0.e(vn * 1e-3))
            return float((vo - u * n) @ n) / (vn * e0) if vn > 0 else np.nan, vn, e0, n

        k, vn, e0, n = kappa()
        kind = plate(ts)[2]
        out = {"t": float(ts), "vn": vn, "kappa": k, "gap": gap, "kind": kind, "v_in": xb[3:], "v_out": xa[3:],
               "C_in": Cb[3:, 3:], "C_out": Ca[3:, 3:]}  # (the arcs at t*: host/level.py's contact)
        if not vn >= VN_MIN:
            self._no("vn")
            return None
        if not k >= OUT_MIN:
            self._no("out")
            return None
        if not K_RANGE[0] <= k <= K_RANGE[1]:
            self._no("range")
            return None
        h = 1e-3
        dk_du = (kappa(du=1.0)[0] - kappa(du=-1.0)[0]) / 2
        dk_dt = (kappa(dt=h)[0] - kappa(dt=-h)[0]) / (2 * h)
        fit_var = (n @ Ca[3:, 3:] @ n + k * k * e0 * e0 * (n @ Cb[3:, 3:] @ n)) / (vn * e0) ** 2
        out["var"] = float(fit_var + (dk_du * SIG_U) ** 2 + (dk_dt * SIG_TS) ** 2)
        out["sd"] = float(np.sqrt(out["var"]))
        return out

    def update(self, m: dict) -> bool:
        """The measurement into the estimate, unless its innovation fails the gate."""
        kind = m["kind"]
        if (m["kappa"] - self.mean) ** 2 / (m["var"] + BIAS[kind] ** 2 + self.sd ** 2) > GATE:
            self._no("gate")
            return False
        s = self.kinds.setdefault(kind, [0.0, 0.0])
        s[0] += 1 / m["var"]
        s[1] += m["kappa"] / m["var"]
        self._combine()
        self.n += 1
        self.last = {**{k: v for k, v in m.items() if k not in ("v_in", "v_out", "C_in", "C_out")},
                     "mean": self.mean, "post_sd": self.sd}
        return True

    def observe(self, t, z, R, t_b: float, plate) -> dict | None:
        """measure, then update: the measurement used, or None."""
        m = self.measure(t, z, R, t_b, plate)
        return m if m is not None and self.update(m) else None
