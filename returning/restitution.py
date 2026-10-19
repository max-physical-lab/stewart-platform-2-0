"""The ball's restitution, learned online from the contacts the camera sees (mm, s; world).

The law (returning/law.json) is the nominal ball's; a real one's e differs ball to ball (the Monte Carlo's
truth: ×U(0.95, 1.05)), and the strike's landing error along the shot follows it (r 0.7, docs/return.md
§5). Model: e = κ·law.e(v_n), κ one number per ball, prior N(1, PRIOR²) (the law's own spread: solve.py
Sigmas.e). Every contact the camera brackets (a passive bounce off the waiting plate, a strike) measures κ:
- the frames around it (the flight filter's 3-D points and their covariances, host/flight.py) are split
  at the contact into a ballistic arc before and one after, each fitted by weighted least squares
  (p0, v0; gravity and the drag of v0 known), the split time t* the one whose two arcs meet best;
- the plate there (the plan's tilt components and stroke at t*: its normal n and speed u along it):
  κ_obs = (v_out − u·n)·n / (−(v_in − u·n)·n · law.e(v_n)), its variance from the two fits' covariances;
- a Gaussian update (the fits' variance plus FLOOR²). `law()` is the law scaled by the mean, `sd` goes to the planner's Sigmas.e.
A contact with fewer than MIN_FRAMES on a side, a normal approach under VN_MIN, or arcs that do not meet
within GAP is not used.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

import numpy as np

from .strike import Law

PRIOR = 0.025  # κ's prior σ (= solve.py Sigmas.e)
SPAN = 0.1  # s of frames on each side of a contact
MIN_FRAMES = 4
VN_MIN = 500.0  # mm/s
GAP = 6.0  # mm: the two arcs' positions at t* (each fit's own error is ~1 mm)
FLOOR = 0.01  # κ's model error per contact (the plate's give under a saturated strike against the law's held
# plate: golf's strikes read 1.5 % apart at a fit σ of 0.8 %)
G = np.array([0.0, 0.0, -9810.0])


def _arc(t, z, W, t0, c):
    """(x [p0, v0] at t0, its covariance) of frames (t, z (n, 3), W (n, 3, 3) inverse covariances)."""
    tau = t - t0
    v = None
    for _ in range(2):  # drag: of the first fit's v0, then of the second's
        acc = G if v is None else G - c * np.linalg.norm(v) * v
        y = z - 0.5 * tau[:, None] ** 2 * acc
        H = np.zeros((len(t), 3, 6))
        H[:, :, :3] = np.eye(3)
        H[:, :, 3:] = tau[:, None, None] * np.eye(3)
        A = np.einsum("nki,nkl,nlj->ij", H, W, H)
        b = np.einsum("nki,nkl,nl->i", H, W, y)
        C = np.linalg.inv(A)
        x = C @ b
        v = x[3:]
    return x, C


@dataclass
class Restitution:
    law0: Law
    mean: float = 1.0
    sd: float = PRIOR
    c: float = 0.0  # drag 1/mm (host/flight.py Flight.c)
    n: int = 0  # contacts used
    last: dict | None = None

    def law(self) -> Law:
        return replace(self.law0, e_val=tuple(self.mean * np.asarray(self.law0.e_val)), source=f"{self.law0.source}·κ")

    def observe(self, t, z, R, t_b: float, plate) -> dict | None:
        """Frames (t (n,), z (n, 3), R (n, 3, 3)) around a contact the filter saw near t_b; plate(t) ->
        (n, u mm/s): the plate's normal and its speed along it. The measurement (and the update) or None."""
        t, z, R = np.asarray(t, float), np.asarray(z, float), np.asarray(R, float)
        keep = np.abs(t - t_b) < SPAN + 0.02
        t, z, W = t[keep], z[keep], np.linalg.inv(R[keep])
        best = None
        for ts in np.arange(t_b - 0.02, t_b + 0.005, 5e-4):
            bi, ai = t < ts, t > ts
            if bi.sum() < MIN_FRAMES or ai.sum() < MIN_FRAMES:
                continue
            xb, Cb = _arc(t[bi], z[bi], W[bi], ts, self.c)
            xa, Ca = _arc(t[ai], z[ai], W[ai], ts, self.c)
            gap = float(np.linalg.norm(xb[:3] - xa[:3]))
            if best is None or gap < best[0]:
                best = (gap, ts, xb, Cb, xa, Ca)
        if best is None or best[0] > GAP:
            return None
        gap, ts, xb, Cb, xa, Ca = best
        n, u = plate(ts)
        n = np.asarray(n, float)
        vn = -float((xb[3:] - u * n) @ n)
        if vn < VN_MIN:
            return None
        e0 = float(self.law0.e(vn * 1e-3))
        out_n = float((xa[3:] - u * n) @ n)
        k = out_n / (vn * e0)
        var = (n @ Ca[3:, 3:] @ n + k * k * e0 * e0 * (n @ Cb[3:, 3:] @ n)) / (vn * e0) ** 2 + FLOOR ** 2
        w0, w1 = 1 / self.sd ** 2, 1 / var
        self.mean = float((w0 * self.mean + w1 * k) / (w0 + w1))
        self.sd = float(np.sqrt(1 / (w0 + w1)))
        self.n += 1
        self.last = {"t": float(ts), "vn": vn, "kappa": float(k), "sd": float(np.sqrt(var)), "gap": gap,
                     "mean": self.mean, "post_sd": self.sd}
        return self.last
