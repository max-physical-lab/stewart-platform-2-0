"""The angular comparison for one powered run, starting from verified rest.

The caller supplies paired samples and labels which ones were acquired while the
platform was confirmed holding. Recreate this window after a session, reference
or stream change. Its residual is diagnostic and carries no calibration authority.
"""

from collections import deque
import math

import numpy as np
from scipy.spatial.transform import Rotation

from .motionalarm import MotionAlarm
from .motionpairs import Pair

REST_S = 0.4
REST_MAX_ROTATION = math.radians(0.05)
MAX_SAMPLE_GAP = 0.025
REST_MIN_SAMPLES = 50
REST_MAX_SAMPLES = 128  # bounded at the existing 200 Hz gyro rate


class MotionWindow:
    """A missing or invalid anchor leaves the entire next motion unobservable."""

    def __init__(self) -> None:
        self._rest: deque[Pair] = deque(maxlen=REST_MAX_SAMPLES)
        self._last_t: float | None = None
        self._moving = False
        self._alarm: MotionAlarm | None = None
        self._bias: np.ndarray | None = None
        self.reason: str | None = "waiting for confirmed rest"
        self._generation = 0

    def observe(self, pair: Pair, *, holding: bool) -> float | None:
        """Compare a motion sample against its pre-move angle and short-term gyro bias."""
        elapsed = None if self._last_t is None else pair.t - self._last_t
        self._last_t = pair.t
        if elapsed is not None and not 0 < elapsed <= MAX_SAMPLE_GAP:
            self._rest.clear()
            self._alarm = None
            self.reason = "paired samples were discontinuous"
        if holding:
            self._resting(pair)
            return None
        if not self._moving:
            self._moving = True
            self._arm()
        if self._alarm is None or self._bias is None:
            return None
        residual = self._alarm.observe(self, self._generation, pair.t, pair.attitude, pair.gyro - self._bias)
        if residual is None:
            self.reason = "angular comparison unavailable"
        return residual

    def _resting(self, pair: Pair) -> None:
        if self._moving:
            self._alarm = None
            self.reason = "waiting for confirmed rest"
            self._moving = False
        self._rest.append(pair)
        while len(self._rest) > 1 and self._rest[1].t <= pair.t - REST_S:
            self._rest.popleft()

    def _arm(self) -> None:
        stills = self._rest
        if len(stills) < REST_MIN_SAMPLES or stills[-1].t - stills[0].t < REST_S:
            self.reason = "insufficient confirmed rest before motion"
        else:
            attitudes = Rotation.from_quat([pair.attitude for pair in stills])
            spread = (attitudes[-1].inv() * attitudes).magnitude().max()
            if spread <= REST_MAX_ROTATION:
                self._bias = np.mean([pair.gyro for pair in stills], axis=0)
                anchor = stills[-1]
                self._generation += 1
                self._alarm = MotionAlarm(
                    self, self._generation, anchor.t, anchor.attitude, anchor.gyro - self._bias, MAX_SAMPLE_GAP
                )
                self.reason = None
            else:
                self.reason = "pre-move attitude was not steady"
        stills.clear()
