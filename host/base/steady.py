"""How steady the plate is held: how much farther its tilt travels than its motion needs.

A hand that trembles goes a longer way to the same place. The way is the length of the asked (roll, pitch) in deg, summed over every small step; the way it
needs is that of the same motion without what is faster than FROM_HZ, which does no work on a ball: 1 deg at 6 Hz moves it 0.07 mm. What is over, per
second, is the tremor of the machine, seen and heard. The length alone does not tell the two apart: the same path took 23 deg/s steady and 21 deg/s
shaking (REAL, 12-25 before and after the crank's law was made faster), 0.9 and 5.2 of it spare."""

from __future__ import annotations

from typing import NamedTuple

import numpy as np
from numpy.typing import ArrayLike
from scipy.signal import butter, sosfiltfilt

FROM_HZ = 6.0
RATE = 200.0  # Hz: the tilt is read at this rate
SPARE_MAX = 1.0  # deg/s: REAL runs seen as steady had 0.7 to 0.9, those of the evening it was seen to shake 1.0 to 5.9


class Travel(NamedTuple):
    spare: float  # deg/s gone beyond what the motion needs
    share: float  # the way gone over the way needed (1: no tremor)


def travel(t: ArrayLike, tilt: ArrayLike) -> Travel | None:
    """`tilt`: the (roll, pitch) deg at each `t` (s; in order, however uneven). None: less than a second of it, too short to say."""
    s, y = np.asarray(t, float), np.asarray(tilt, float).reshape(-1, 2)
    if len(s) < 2 or s[-1] - s[0] < 1.0:
        return None
    g = np.arange(s[0], s[-1], 1 / RATE)
    gone = np.column_stack([np.interp(g, s, y[:, k]) for k in (0, 1)])
    needed = sosfiltfilt(butter(3, FROM_HZ, fs=RATE, output="sos"), gone, axis=0)
    way, least = (float(np.hypot(*np.diff(a, axis=0).T).sum()) / (g[-1] - g[0]) for a in (gone, needed))
    return Travel(way - least, way / max(least, 1e-9))
