"""Where a ball kept at rest began to move (host/wallrest.py, the way out by the gate: docs/rally.md §4.12).

The frames a..k−1 of a ball that was held still and is now found moving (its frames left the gate of one point): the
change point s where "still until s, then x₀ + v·τ + ½g·τ² (gravity known, x₀ and v free)" fits best —

    cost(s) = χ²(frames a..s−1 about their weighted mean) + χ²(frames s..k−1 about the moving model),

the frames' own covariances (3×3, along the ray and across it) in both. A ball seen already falling or flying fits "moving
from the first frame" (s = a: all the frames are the new flight's); a hand's slide or a toss after a hold fits its own
onset, so the filter restarts there and not on the stationary frames before it (a later onset than the first frame needs SHIFT_CHI2 of evidence) (flown through the model's gravity they read a
slide at 300 mm/s as v_z ≈ −1300 mm/s with σ_vz 70, a toss up at 2 m/s as −900…−2200).
"""

from __future__ import annotations

import numpy as np

MIN_MOVE = 4  # frames the moving model needs at least (6 parameters per coordinate triple: x₀, v)
SHIFT_CHI2 = 40.0  # the χ² a later change point must win over "moving from the first frame": a ball seen falling from
# the start (2 px: the frames hardly tell a late onset from none) keeps all its frames, a hold's end is a clear step


def still_chi2(z: np.ndarray, I: np.ndarray) -> float:
    """χ² of frames z (n, 3) with information matrices I (n, 3, 3) about their weighted mean."""
    if len(z) < 2:
        return 0.0
    mu = np.linalg.solve(I.sum(0), np.einsum("nij,nj->i", I, z))
    e = z - mu
    return float(np.einsum("ni,nij,nj->", e, I, e))


def moving_chi2(t: np.ndarray, z: np.ndarray, I: np.ndarray, g: float) -> float:
    """χ² of frames (t s, z (n, 3) mm, I (n, 3, 3) mm⁻²) about x₀ + v·τ + ½·(0, 0, −g)·τ², τ = t − t[0], x₀ and v free (WLS)."""
    tau = t - t[0]
    y = z.copy()
    y[:, 2] += 0.5 * g * tau * tau
    S0 = I.sum(0)
    S1 = np.einsum("n,nij->ij", tau, I)
    S2 = np.einsum("n,nij->ij", tau * tau, I)
    N = np.block([[S0, S1], [S1, S2]])
    b = np.concatenate([np.einsum("nij,nj->i", I, y), np.einsum("n,nij,nj->i", tau, I, y)])
    theta = np.linalg.solve(N, b)
    return float(np.einsum("ni,nij,nj->", y, I, y) - b @ theta)


def onset_costs(t: np.ndarray, z: np.ndarray, R: np.ndarray, g: float) -> np.ndarray:
    """cost(s) for s = 0 … n − MIN_MOVE (module doc); t s, z (n, 3) mm, R (n, 3, 3) mm² the frames' covariances, g mm/s²."""
    n = len(t)
    I = np.linalg.inv(R)
    return np.array([still_chi2(z[:s], I[:s]) + moving_chi2(t[s:], z[s:], I[s:], g) for s in range(n - MIN_MOVE + 1)])


def motion_onset(t: np.ndarray, z: np.ndarray, R: np.ndarray, g: float) -> int:
    """The change point s (index into the frames given, 0 ≤ s ≤ n − MIN_MOVE) of "still, then moving" (module doc); 0 when
    fewer than MIN_MOVE + 1 frames, or when no later s wins SHIFT_CHI2. The evidence is the χ² gain over the best fit's own
    χ² per degree of freedom when that is above 1: the frames' covariances are the filter's guess of the noise, which at 2 px
    is far too small before it is learned (seed 2194: a falling ball read "still for 8 frames", gain 84, fit χ²/dof ~3)."""
    if len(t) <= MIN_MOVE:
        return 0
    cost = onset_costs(t, z, R, g)
    s = int(np.argmin(cost))
    scale = max(1.0, float(cost[s]) / max(1, 3 * len(t) - 9))
    return s if (cost[0] - cost[s]) / scale > SHIFT_CHI2 else 0
