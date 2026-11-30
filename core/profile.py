"""Motion profiles on τ ∈ [0, 1] (clipped): the shapes every move, ramp and fade is timed by."""

from __future__ import annotations

import numpy as np


def min_jerk(tau: float) -> tuple[float, float, float]:
    """The min-jerk profile u(τ) = 10τ³ − 15τ⁴ + 6τ⁵ and its first and second derivatives: (u, du/dτ, d²u/dτ²)."""
    t = min(max(tau, 0.0), 1.0)
    return t ** 3 * (10 - 15 * t + 6 * t * t), 30 * t * t * (1 - t) ** 2, 60 * t * (1 - t) * (1 - 2 * t)


def min_jerk_u(tau):
    """u(τ) alone, for an array of τ (clipped)."""
    t = np.clip(np.asarray(tau, float), 0.0, 1.0)
    return t ** 3 * (10 - 15 * t + 6 * t * t)


def along(q0, q1, s: float) -> np.ndarray:
    """The min-jerk path from q0 to q1 at s ∈ [0, 1] (clipped): q0 + (q1 − q0)·u(s)."""
    return np.asarray(q0, float) + (np.asarray(q1, float) - np.asarray(q0, float)) * min_jerk(s)[0]


def smoothstep(u):
    """The cubic ease 3u² − 2u³ (scalar or array, u clipped to [0, 1]): zero slope at both ends."""
    u = np.clip(u, 0.0, 1.0)
    return u * u * (3 - 2 * u)
