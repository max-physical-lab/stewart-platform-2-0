"""A bounded, causal join of expected attitude and calibrated body gyro samples.

Sample times are on a common clock; receipt is a separate monotonic horizon.  The
caller owns calibration, session boundaries, deadlines and the chosen lag.
"""

from collections import deque
from dataclasses import dataclass
import math

import numpy as np
from scipy.spatial.transform import Rotation, Slerp


@dataclass(frozen=True)
class Pair:
    t: float  # gyro sample time, common clock
    attitude: np.ndarray  # xyzw, plate-to-base at t - lag
    gyro: np.ndarray  # calibrated body rad/s


class MotionPairs:
    """Pair every gyro in order, or latch an explicit invalid reason for the motion."""

    def __init__(self, lag, max_attitude_gap, max_gyro_gap, max_wait, max_attitudes, max_gyros):
        values = (lag, max_attitude_gap, max_gyro_gap, max_wait)
        if not all(math.isfinite(v) for v in values) or min(values[1:]) <= 0:
            raise ValueError("lag must be finite; gaps and wait must be finite and positive")
        if any(not isinstance(n, int) or isinstance(n, bool) or n < 2 for n in (max_attitudes, max_gyros)):
            raise ValueError("capacities must be integers of at least two")
        self.lag, self.max_attitude_gap, self.max_gyro_gap, self.max_wait = values
        self.max_attitudes, self.max_gyros = max_attitudes, max_gyros
        self.attitudes = deque()
        self.gyros = deque()
        self.last_attitude = self.last_gyro = self.horizon = None
        self.invalid = None

    def _clock(self, receipt):
        try:
            good = math.isfinite(receipt) and (self.horizon is None or receipt >= self.horizon)
        except (TypeError, ValueError):
            good = False
        if not good:
            self.invalid = "receipt_order"
            return False
        self.horizon = receipt
        if self.gyros and receipt > self.gyros[0][2] + self.max_wait:
            self.invalid = "deadline"
            return False
        return True

    def attitude(self, t, xyzw, receipt):
        if self.invalid or not self._clock(receipt):
            return []
        try:
            q = np.asarray(xyzw, dtype=float)
            good_time = math.isfinite(t)
        except (TypeError, ValueError, OverflowError):
            self.invalid = "attitude_invalid"
            return []
        if not good_time or q.shape != (4,) or not np.isfinite(q).all():
            self.invalid = "attitude_invalid"
        elif not 0 < np.linalg.norm(q) < np.inf:
            self.invalid = "attitude_invalid"
        elif self.last_attitude is not None and t <= self.last_attitude:
            self.invalid = "attitude_order"
        elif self.last_attitude is not None and t - self.last_attitude > self.max_attitude_gap:
            self.invalid = "attitude_gap"
        elif len(self.attitudes) == self.max_attitudes:
            self.invalid = "attitude_overrun"
        else:
            self.attitudes.append((t, Rotation.from_quat(q)))
            self.last_attitude = t
            return self._drain()
        return []

    def gyro(self, t, xyz, receipt):
        if self.invalid or not self._clock(receipt):
            return []
        try:
            w = np.asarray(xyz, dtype=float)
            good_time = math.isfinite(t)
        except (TypeError, ValueError, OverflowError):
            self.invalid = "gyro_invalid"
            return []
        if not good_time or w.shape != (3,) or not np.isfinite(w).all():
            self.invalid = "gyro_invalid"
        elif self.last_gyro is not None and t <= self.last_gyro:
            self.invalid = "gyro_order"
        elif self.last_gyro is not None and t - self.last_gyro > self.max_gyro_gap:
            self.invalid = "gyro_gap"
        elif len(self.gyros) == self.max_gyros:
            self.invalid = "gyro_overrun"
        else:
            self.gyros.append((t, w.copy(), receipt))
            self.last_gyro = t
            return self._drain()
        return []

    def advance(self, receipt):
        """Advance the receipt clock even when neither stream has produced a sample."""
        if self.invalid or not self._clock(receipt):
            return []
        return self._drain()

    def _drain(self):
        paired = []
        while self.gyros and self.attitudes:
            t, w, _ = self.gyros[0]
            target = t - self.lag
            if not math.isfinite(target) or target < self.attitudes[0][0]:
                self.invalid = "attitude_gap"
                break
            while len(self.attitudes) > 1 and self.attitudes[1][0] <= target:
                self.attitudes.popleft()
            a, q = self.attitudes[0]
            if target == a:
                rotation = q
            elif len(self.attitudes) < 2:
                break
            else:
                b, r = self.attitudes[1]
                rotation = Slerp([a, b], Rotation.concatenate([q, r]))([target])[0]
            paired.append(Pair(t, rotation.as_quat(), w))
            self.gyros.popleft()
        return paired
