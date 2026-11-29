"""The min-jerk profile: the one definition in the repo (P1.14b2). u(τ) = 10τ³ − 15τ⁴ + 6τ⁵ on τ ∈ [0, 1] (clipped), with its first and
second derivatives. Pure numpy: host/plan.py (the planner), host/crankmode (the crank rig's ramps) and host/shadow/anchor.py all use it."""

from __future__ import annotations

import numpy as np


def min_jerk(tau: float) -> tuple[float, float, float]:
    """(u, du/dτ, d²u/dτ²)."""
    t = min(max(tau, 0.0), 1.0)
    return t ** 3 * (10 - 15 * t + 6 * t * t), 30 * t * t * (1 - t) ** 2, 60 * t * (1 - t) * (1 - 2 * t)


def along(q0, q1, s: float) -> np.ndarray:
    """The min-jerk path from q0 to q1 at s ∈ [0, 1] (clipped): q0 + (q1 − q0)·u(s)."""
    return np.asarray(q0, float) + (np.asarray(q1, float) - np.asarray(q0, float)) * min_jerk(s)[0]
