"""The camera's mount tilt read off a serve: a ball let go still falls straight down under gravity and drag (no plate,
no wall), so in the host's camera frame its horizontal acceleration is the mount's turn: a camera turned by ρ (rad,
small) sees gravity g + ρ × g, i.e. (−G·ρ_y, G·ρ_x) horizontally. A camera turned 0.5° read the incoming velocity turned
0.5° (~35 mm/s on a 4 m/s ball) and the next contact 33 mm rms off (1/8 failed); 1° failed 5/24 rallies within their
first 6 hits (docs/rally.md §4.7) — before any hit-to-hit learning has a landing to learn from.

`fit`: weighted least squares over the serve's frames (each frame's 3-D point and its covariance, host/flight.py
_measure; uncorrected) of p(τ) = p0 + v0·τ + ½(g + b)·τ² + D(τ) + m·S(τ): b = (b_x, b_y, 0) the tilt's, D the drag's own
displacement (−c|v|v twice integrated along the first pass's track), S the Magnus lift of a spin the ball may carry
(a = c_l·ω × v: across a vertical fall, horizontal and ∝ |v|; S = ∫∫|v_z|/V0, m in mm/s² at V0), b under the prior
N(0, (G·σ_prior)²), m under N(0, (c_l·V0·SPIN)²): 10 unknowns. Over a fall from rest Magnus (∝ τ³) and tilt (∝ τ²) are
~0.99 correlated: one fall cannot tell them apart, so the spin is bounded by its prior (a hand's drop: SPIN rad/s) and
its share is in b's covariance (σ_b 28 → 31 mm/s² at 0.6 mm), never fitted free. At 1 px over a 0.3 s fall (~37
frames) b's σ is ~40 mm/s² (~0.2°); the yaw (about the vertical) does not turn gravity and is not read.

`check`: the read is a still ball's fall only if the model holds — the residuals' χ² across the rays within its 99.9 %
(a bounce, a ball that met a hand; along the ray the noise is the diameter's, still its prior through most of a serve
— 40 of its 4th differences, ~44 frames, against a serve's ~37 — and 1.7–2.7× short at 1–1.6 px: the full χ² failed
17 of 24 serves of the 1° arm; MODEL_MM beside the noise), the horizontal v0 ≈ 0 (a still ball's velocity is 0 in any frame: a toss is not;
v0_z turned by ρ ≤ RHO_MAX allowed), v0_z not rising (a toss up; a held ball's frames before its fall read as one
thrown up and caught by gravity: 12 held frames, 0.1 s, fit with v0_z ≈ +0.9 m/s inside the χ²), |ρ| ≤ RHO_MAX (a mount turned more is not one the rally was set up with: the read
is the model's failure, a spin past its prior). host/tiltlearn.py fuses the reads of every serve robustly.
"""

from __future__ import annotations

import numpy as np

from .units import G_MM
N_MIN = 15  # frames before the first fit
EVERY = 4  # frames between refits
CHI2 = 11.6  # χ²₂'s 99.7 % (3σ)
SPIN = 6.0  # rad/s: the spin a hand's drop may give the ball (its prior's σ, per horizontal axis)
V0 = 1000.0  # mm/s: S's speed scale
RHO_MAX = np.radians(3.0)  # rad: the largest mount turn a read may say (2σ of the 1° stress arm per axis, both axes)
V0_TOL = 20.0  # mm/s: a hand's release beside the read's own 3σ
MODEL_MM = 0.3  # mm across the ray: the 3-D point's own model error (the mount's place and turn, the slabs' refraction
# at the believed level) beside the pixel noise, in the χ² only: a 0.23 px camera's serves (0.28 mm) failed it 4 of 4
Z999 = 3.09  # the normal's 99.9 % (χ² gate: Wilson–Hilferty)


def fit(t, z, R, c: float, prior_rad: float, cl: float = 0.0) -> dict:
    """{rho (3,) rad with ρ_z = 0, cov (2, 2), chi2, dof, v0 (3,) mm/s, v0_cov (2, 2)} from frames at t (N,), points
    z (N, 3) mm, covariances R (N, 3, 3) in the camera frame; c the drag (1/mm), cl the ball's lift (catching/flight.py
    lift_c: 0, no Magnus term)."""
    t, z, R = np.asarray(t, float), np.asarray(z, float), np.asarray(R, float)
    tau = t - t[0]
    n = len(t)
    k = 10 if cl > 0 else 8
    A = np.zeros((n, 3, k))
    A[:, :, :3] = np.eye(3)
    A[:, :, 3:6] = tau[:, None, None] * np.eye(3)
    A[:, 0, 6] = A[:, 1, 7] = 0.5 * tau * tau
    y = z.copy()
    y[:, 2] += 0.5 * G_MM * tau * tau
    L = np.linalg.cholesky(np.linalg.inv(R))  # W = L Lᵀ: rows whitened by Lᵀ
    Wt = np.transpose(L, (0, 2, 1))
    prior = np.zeros((k - 6, k))
    prior[0, 6] = prior[1, 7] = 1.0 / (G_MM * prior_rad)
    if k == 10:
        prior[2, 8] = prior[3, 9] = 1.0 / (cl * V0 * SPIN)
    T = tau[-1] if n > 1 else 1.0
    vz0 = (z[-1, 2] - z[0, 2]) / max(T, 1e-9) + 0.5 * G_MM * T  # (the first pass's S: the fall's mean v_z)
    x: np.ndarray | None = None
    M = r = np.zeros(0)
    for _ in range(2):  # the second pass with the drag (and S) along the first's track
        v = np.zeros((n, 3))
        v[:, 2] = vz0 - G_MM * tau
        yy = y
        if x is not None:
            v = x[3:6][None, :] + tau[:, None] * np.array([x[6], x[7], -G_MM])
            a = -c * np.linalg.norm(v, axis=1)[:, None] * v
            yy = y - _twice(a, tau)
        if k == 10:
            s = _twice(np.abs(v[:, 2:3]) / V0, tau)[:, 0]
            A[:, 0, 8] = A[:, 1, 9] = s
        M = np.concatenate([(Wt @ A).reshape(-1, k), prior])
        r = np.concatenate([(Wt @ yy[:, :, None]).reshape(-1), np.zeros(k - 6)])
        x, *_ = np.linalg.lstsq(M, r, rcond=None)
    assert x is not None
    e = (A @ x[:, None])[..., 0] - yy  # mm: the fit's residual per frame
    w, V = np.linalg.eigh(R)  # (ascending: the two across the ray first, σ_px·D/f ≪ D·σ_d/d along it)
    lat = np.einsum("nik,ni->nk", V[:, :, :2], e)
    cov = np.linalg.inv(M.T @ M)
    J = np.array([[0.0, 1.0], [-1.0, 0.0]]) / G_MM  # (ρ_x, ρ_y) = (b_y, −b_x)/G
    return {"rho": np.array([x[7] / G_MM, -x[6] / G_MM, 0.0]), "cov": J @ cov[6:8, 6:8] @ J.T,
            "chi2": float((lat * lat / (w[:, :2] + MODEL_MM ** 2)).sum()), "dof": 2 * n - 6, "v0": x[3:6].copy(),
            "v0_cov": cov[3:6, 3:6].copy()}


def _twice(a, tau) -> np.ndarray:
    """a (N, k) integrated twice over tau (trapezoid), 0 and its rate 0 at tau[0]."""
    dt = np.diff(tau)[:, None]
    v = np.concatenate([np.zeros((1, a.shape[1])), np.cumsum(0.5 * (a[1:] + a[:-1]) * dt, 0)])
    return np.concatenate([np.zeros((1, a.shape[1])), np.cumsum(0.5 * (v[1:] + v[:-1]) * dt, 0)])


def chi2_999(dof: int) -> float:
    """χ²'s 99.9 % point at dof (Wilson–Hilferty: within 1 % from dof 10)."""
    k = max(int(dof), 1)
    h = 2.0 / (9.0 * k)
    return k * (1.0 - h + Z999 * np.sqrt(h)) ** 3


def check(r: dict) -> str | None:
    """Why the read `r` (fit) is not a still ball's fall (module doc), or None."""
    if not np.all(np.isfinite(r["rho"])) or not np.all(np.isfinite(r["cov"])):
        return "nan"
    if r["chi2"] > chi2_999(r["dof"]):
        return "chi2"
    v0, vc = np.asarray(r["v0"], float), np.asarray(r["v0_cov"], float)
    sd = float(np.sqrt(max(float(np.linalg.eigvalsh(vc[:2, :2]).max()), 0.0)))
    if float(np.hypot(v0[0], v0[1])) > 3.0 * sd + abs(v0[2]) * np.tan(RHO_MAX) + V0_TOL:
        return "v0"
    if v0[2] > 3.0 * float(np.sqrt(max(vc[2, 2], 0.0))) + V0_TOL:
        return "rise"  # (a ball let go does not rise: a toss up, or a held ball's frames before its fall)
    if float(np.hypot(*r["rho"][:2])) > RHO_MAX:
        return "rho"
    return None


def significant(rho, cov, chi2: float = CHI2) -> bool:
    """The tilt read is taken only past the χ²₂ gate (ρᵀΣ⁻¹ρ > CHI2): one serve reads it to ~0.2° at 1 px and ~0.5°
    at 2 px, and a turn read wrong by 0.4° (a true 0.02°, seed 2005 at 0.92 px) did worse than none — the estimate
    off by that much missed every wall bounce's learning and failed at hit 3 in every arm. A mount turned 0.5–1° is
    read past the gate; the landing's bias learner (host/wallearn.py Aim) takes what is left either way."""
    r = np.asarray(rho, float)[:2]
    return bool(r @ np.linalg.solve(np.asarray(cov, float), r) > chi2)


def rot(w) -> np.ndarray:
    """The rotation by the vector w (rad)."""
    w = np.asarray(w, float)
    a = float(np.linalg.norm(w))
    if a == 0.0:
        return np.eye(3)
    k = w / a
    K = np.array([[0.0, -k[2], k[1]], [k[2], 0.0, -k[0]], [-k[1], k[0], 0.0]])
    return np.eye(3) + np.sin(a) * K + (1.0 - np.cos(a)) * K @ K
