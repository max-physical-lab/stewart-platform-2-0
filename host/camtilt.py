"""The camera's mount tilt read off the serve: a ball let go still falls straight down under gravity and drag alone (no
spin, no lift, no plate), so in the host's camera frame its horizontal acceleration is the mount's turn: a camera
turned by ρ (rad, small) sees gravity g + ρ × g, i.e. (−G·ρ_y, G·ρ_x) horizontally. A camera turned 0.5° read the
incoming velocity turned 0.5° (~35 mm/s on a 4 m/s ball) and the next contact 33 mm rms off (1/8 failed); 1° failed
5/24 rallies within their first 6 hits (docs/rally.md §4.7) — before any hit-to-hit learning has a landing to learn from.

`fit`: weighted least squares over the serve's frames (each frame's 3-D point and its covariance, host/flight.py
_measure; uncorrected) of p(τ) = p0 + v0·τ + ½(g + b)·τ² + D(τ), b = (b_x, b_y, 0), D the drag's own displacement
(−c|v|v twice integrated along the first pass's track), b under the prior N(0, (G·σ_prior)²): 8 unknowns. At 1 px
over a 0.33 s fall (~40 frames) b's σ is ~40 mm/s² (~0.2°); the yaw (about the vertical) does not turn gravity and
is not read (it moves the ball's horizontal positions by r·ρ_z: ≤ 5 mm at the wall per degree).
"""

from __future__ import annotations

import numpy as np

G_MM = 9810.0
N_MIN = 15  # frames before the first fit
EVERY = 4  # frames between refits
CHI2 = 11.6  # χ²₂'s 99.7 % (3σ)


def fit(t, z, R, c: float, prior_rad: float) -> tuple[np.ndarray, np.ndarray]:
    """(ρ (3,) rad with ρ_z = 0, its 2×2 covariance) from frames at t (N,), points z (N, 3) mm, covariances R (N, 3, 3)
    in the camera frame; c the drag (1/mm)."""
    t, z, R = np.asarray(t, float), np.asarray(z, float), np.asarray(R, float)
    tau = t - t[0]
    n = len(t)
    A = np.zeros((n, 3, 8))
    A[:, :, :3] = np.eye(3)
    A[:, :, 3:6] = tau[:, None, None] * np.eye(3)
    A[:, 0, 6] = A[:, 1, 7] = 0.5 * tau * tau
    y = z.copy()
    y[:, 2] += 0.5 * G_MM * tau * tau
    L = np.linalg.cholesky(np.linalg.inv(R))  # W = L Lᵀ: rows whitened by Lᵀ
    Wt = np.transpose(L, (0, 2, 1))
    prior = np.zeros((2, 8))
    prior[0, 6] = prior[1, 7] = 1.0 / (G_MM * prior_rad)
    x: np.ndarray | None = None
    M = np.zeros((0, 8))
    for _ in range(2):  # the second pass with the drag along the first's track
        if x is not None:
            v = x[3:6][None, :] + tau[:, None] * np.array([x[6], x[7], -G_MM])
            a = -c * np.linalg.norm(v, axis=1)[:, None] * v
            vd = np.concatenate([[np.zeros(3)], np.cumsum(0.5 * (a[1:] + a[:-1]) * np.diff(tau)[:, None], 0)])
            D = np.concatenate([[np.zeros(3)], np.cumsum(0.5 * (vd[1:] + vd[:-1]) * np.diff(tau)[:, None], 0)])
            yy = y - D
        else:
            yy = y
        M = np.concatenate([(Wt @ A).reshape(-1, 8), prior])
        r = np.concatenate([(Wt @ yy[:, :, None]).reshape(-1), np.zeros(2)])
        x, *_ = np.linalg.lstsq(M, r, rcond=None)
    assert x is not None
    cov = np.linalg.inv(M.T @ M)[6:, 6:]
    J = np.array([[0.0, 1.0], [-1.0, 0.0]]) / G_MM  # (ρ_x, ρ_y) = (b_y, −b_x)/G
    return np.array([x[7] / G_MM, -x[6] / G_MM, 0.0]), J @ cov @ J.T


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
