"""What the generators share: a path's fade (it starts and ends at rest on home) and the per-axis peak `amp` (one number is every axis)."""

from __future__ import annotations

import numpy as np

from core.profile import smoothstep


def six(v) -> np.ndarray:
    """`v` (one number or six) as six numbers, each finite and ≥ 0 (ValueError otherwise)."""
    a = np.broadcast_to(np.asarray(v, float), 6).copy()
    if not np.all(np.isfinite(a)) or (a < 0).any():
        raise ValueError(f"amp {v!r}: one number or six, ≥ 0")
    return a


def fade(t: float, secs: float, ramp: float) -> float:
    """1 between the two smoothstep ramps of `ramp` s at the ends of a path of `secs` s (0 at both ends)."""
    return smoothstep(t / ramp) * smoothstep((secs - t) / ramp) if ramp > 0 else 1.0


def check_ramp(secs: float, ramp: float) -> None:
    if not secs > 0 or not 0 < ramp <= secs / 2:
        raise ValueError(
            f"secs {secs!r}, ramp {ramp!r}: want secs > 0, 0 < ramp ≤ secs/2 (it starts and ends at rest on home)"
        )
