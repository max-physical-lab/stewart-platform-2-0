"""The acceleration every run and stream is held to (X68), at the crank, deg/s².

Two bounds; the lower governs:
  A_MOTOR_BOUND  86,650 deg/s²: the motor's bound (doc 16 row 6: 0.8·amax/N).
  A_FAIL_OBS     70,833 deg/s²: the transmission skipped at this per-sample acceleration on 2026-11-29 (run-20261129-191913, the
                 FW_FOLLOW_WIN step test: leg 0 lost 29.5° against its motor). 154 recorded cosine runs, the largest 9,719 deg/s², never
                 skipped. The true transmission limit lies between those two (L5, being measured).
The comparison is strict: a run at the failure's own acceleration is refused (`within`).
"""

from __future__ import annotations

import numpy as np

A_MOTOR_BOUND = 86650.0  # deg/s²
A_FAIL_OBS = 70833.0  # deg/s²: the observed failure (strict: at or above it is refused)
A_LIM = min(A_MOTOR_BOUND, A_FAIL_OBS)  # deg/s²
A_LIM_NOTE = ("transmission failure observed 2026-11-29 run-20261129-191913 (X68); true limit between 9.7k (verified) and 70.8k (failed), "
              "measuring (L5)")


def within(acc: float) -> bool:
    """True when an acceleration (deg/s²) is strictly under the bound."""
    return acc < A_LIM


def clamp_room(room_motor, ratio: float):
    """The stream's room per leg (motor rad/s²) at most A_LIM at the crank: crank = motor / ratio, so the cap is A_LIM·ratio in motor units."""
    return np.minimum(room_motor, np.radians(A_LIM) * ratio)
