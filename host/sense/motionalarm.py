"""Causal, session-bound shadow comparison of relative plate rotations.

The caller supplies paired, trusted samples on one clock: expected plate-to-base
attitude as an xyzw quaternion and calibrated gyro angular velocity in the plate
frame (rad/s). This observer neither establishes zero nor commands the machine.
"""

from __future__ import annotations

import math
from typing import Any

import numpy as np
from scipy.spatial.transform import Rotation


def _sample(t: float, attitude: Any, gyro: Any) -> tuple[float, Rotation, np.ndarray]:
    t = float(t)
    q = np.asarray(attitude, dtype=float)
    w = np.asarray(gyro, dtype=float)
    if not math.isfinite(t) or q.shape != (4,) or w.shape != (3,):
        raise ValueError("invalid sample shape or time")
    norm = np.linalg.norm(q)
    if not np.isfinite(q).all() or not np.isfinite(w).all() or not math.isfinite(norm) or norm == 0:
        raise ValueError("invalid rotation or gyro")
    return t, Rotation.from_quat(q), w.copy()


class MotionAlarm:
    """Compare accumulated gyro rotation with expected rotation, without a threshold.

    A source and generation identify one anchor. A bad or discontinuous sample
    permanently invalidates it; a sample from another source is simply rejected.
    `max_gap` is the caller's maximum allowed interval in seconds, not an alarm
    threshold. Only the previous sample and accumulated rotation are retained.
    """

    def __init__(self, source: object, generation: object, t: float, attitude: Any, gyro: Any, max_gap: float):
        self.max_gap = float(max_gap)
        if not math.isfinite(self.max_gap) or self.max_gap <= 0:
            raise ValueError("max_gap must be finite and positive")
        self.t, self.anchor, self.gyro = _sample(t, attitude, gyro)
        self.source, self.generation = source, generation
        self.integrated = Rotation.identity()
        self.valid = True

    def observe(self, source: object, generation: object, t: float, attitude: Any, gyro: Any) -> float | None:
        """Return angular disagreement in radians, or None when unobservable."""
        if source is not self.source or generation != self.generation or not self.valid:
            return None
        try:
            now, expected, rate = _sample(t, attitude, gyro)
        except (TypeError, ValueError, OverflowError):
            self.valid = False
            return None
        dt = now - self.t
        if not 0 < dt <= self.max_gap:
            self.valid = False
            return None
        delta = (self.gyro * 0.5 + rate * 0.5) * dt
        if not np.isfinite(delta).all() or not math.isfinite(float(np.linalg.norm(delta))):
            self.valid = False
            return None
        self.integrated = self.integrated * Rotation.from_rotvec(delta)
        self.t, self.gyro = now, rate
        relative = self.anchor.inv() * expected
        return float((relative.inv() * self.integrated).magnitude())

    def invalidate(self) -> None:
        """Retire the anchor when its session, calibration or stream ends."""
        self.valid = False
