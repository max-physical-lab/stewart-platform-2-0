"""How steady the plate is held: the part of its asked tilt rate faster than a ball's motion needs, in deg/s rms.

A ball on a tilted plate moves by the tilt's double integral over time: 1 deg at 6 Hz moves it 0.07 mm. What a law asks above that is no work on the ball, only a tremor of
the machine, seen and heard."""

from __future__ import annotations

import numpy as np
from numpy.typing import ArrayLike
from scipy.signal import butter, sosfiltfilt

FROM_HZ = 6.0
RATE = 200.0  # Hz: the asked tilt is read at this rate (its ticks are 400 to 800 a second)


def tremor(t: ArrayLike, tilt: ArrayLike) -> float | None:
    """`tilt`: the asked (roll, pitch) deg at each `t` (s); None: too short to say."""
    s, y = np.asarray(t, float), np.asarray(tilt, float)
    if len(s) < 2 or s[-1] - s[0] < 1.0:
        return None
    g = np.arange(s[0], s[-1], 1 / RATE)
    even = np.column_stack([np.interp(g, s, y[:, k]) for k in (0, 1)])
    fast = sosfiltfilt(butter(3, FROM_HZ, "high", fs=RATE, output="sos"), np.gradient(even, 1 / RATE, axis=0), axis=0)
    return float(np.sqrt((fast**2).sum(1).mean()))
