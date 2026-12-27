"""How steady the plate is held: how much farther its tilt travels than its motion needs.

A hand that trembles goes a longer way to the same place. The way is the length of the asked (roll, pitch) in deg, summed over every small step; the way it
needs is that of the same motion without what is faster than FROM_HZ, which does no work on a ball: 1 deg at 6 Hz moves it 0.07 mm. What is over, per
second, is the tremor of the machine, seen and heard. The length alone does not tell the two apart: the same path took 23 deg/s steady and 21 deg/s
shaking (REAL, 12-25 before and after the crank's law was made faster), 0.9 and 5.2 of it spare.

Between SHAKE_HZ and FROM_HZ a tilt does work on the ball, and still looks like a tremor where the ball did not need it: a plate that answers every bump of a
felt ball. `shake` tells how much of that there is; no mark judges it, for a push or a move to a point needs it."""

from __future__ import annotations

from typing import NamedTuple

import numpy as np
from numpy.typing import ArrayLike

FROM_HZ = 6.0
SHAKE_HZ = 1.5
RATE = 200.0  # Hz: the tilt is read at this rate
PAD_S = 1.0  # s
SPARE_MAX = 1.0  # deg/s: REAL runs seen as steady had 0.7 to 0.9, those of the evening it was seen to shake 1.0 to 5.9


class Travel(NamedTuple):
    spare: float  # deg/s gone beyond what the motion needs
    share: float  # the way gone over the way needed (1: no tremor)


def _slow(y: np.ndarray) -> np.ndarray:
    """`y` (n, 2) at RATE without what is faster than FROM_HZ, not delayed: a 3rd-order Butterworth there and back, its gain 1 / (1 + (f / FROM_HZ)^6).
    Turned about its two ends for PAD_S, so that it does not ring there. (By numpy: scipy.signal costs a hub 64 MB.)"""
    k = min(int(PAD_S * RATE), len(y) - 1)
    z = np.concatenate([2 * y[0] - y[k:0:-1], y, 2 * y[-1] - y[-2 : -k - 2 : -1]])
    line = np.linspace(z[0], z[-1], len(z))  # (what is left starts and ends at 0: the transform goes round)
    gain = 1 / (1 + (np.fft.rfftfreq(len(z), 1 / RATE) / FROM_HZ) ** 6)
    return (np.fft.irfft(np.fft.rfft(z - line, axis=0) * gain[:, None], len(z), axis=0) + line)[k : k + len(y)]


def shake(t: ArrayLike, tilt: ArrayLike) -> float | None:
    """deg/s rms that the (roll, pitch) deg asked at each `t` turns at between SHAKE_HZ and FROM_HZ. None: less than a second of it."""
    s, y = np.asarray(t, float), np.asarray(tilt, float).reshape(-1, 2)
    if len(s) < 2 or s[-1] - s[0] < 1.0:
        return None
    g = np.arange(s[0], s[-1], 1 / RATE)
    turn = np.gradient(np.column_stack([np.interp(g, s, y[:, k]) for k in (0, 1)]), 1 / RATE, axis=0)
    f, power = np.fft.rfftfreq(len(g), 1 / RATE), np.abs(np.fft.rfft(turn, axis=0)) ** 2
    return float(np.sqrt(2 * power[(f >= SHAKE_HZ) & (f < FROM_HZ)].sum())) / len(g)


def travel(t: ArrayLike, tilt: ArrayLike) -> Travel | None:
    """`tilt`: the (roll, pitch) deg at each `t` (s; in order, however uneven). None: less than a second of it, too short to say."""
    s, y = np.asarray(t, float), np.asarray(tilt, float).reshape(-1, 2)
    if len(s) < 2 or s[-1] - s[0] < 1.0:
        return None
    g = np.arange(s[0], s[-1], 1 / RATE)
    gone = np.column_stack([np.interp(g, s, y[:, k]) for k in (0, 1)])
    needed = _slow(gone)
    way, least = (float(np.hypot(*np.diff(a, axis=0).T).sum()) / (g[-1] - g[0]) for a in (gone, needed))
    return Travel(way - least, way / max(least, 1e-9))
