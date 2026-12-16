"""The plate IMU at rest: its mean specific force (gravity, unit, sensor frame) and mean rate, read through the stored calibration (host/cal/imucal.py).

What the IMU's checks take from a still window (the tilt watch host/calrun/tiltwatch.py, the camera guard's veto host/calrun/slipguard.py, the
whole-turn judge host/calrun/restwindow.py). The IMU only detects (#958): the whole-turn choosing, the probe moves and `calrun.zero.apply{source:"imu"}`
that lived here are retired, the board's vision calibration is the one truth (tag `archive/calib-pre-rewrite` holds the old code)."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass

import numpy as np

from host.base.refused import Refused
from host.cal import imucal
from host.calrun.imuwindow import MIN_SAMPLES, SECS, read_texts
from host.sense import imumount as IM


@dataclass(frozen=True)
class Rest:
    """The plate at rest as the IMU saw it: gravity (unit, sensor frame, bias and gain removed), the gyro's mean rate there (rad/s, sensor axes: its
    bias at rest) and the ESP stamps (s mod 100) of the window's first and last sample."""

    f: np.ndarray
    w: np.ndarray
    first: float
    last: float


def rest(machine, cal: imucal.Cal | None = None, between: Callable[[], None] | None = None) -> Rest:
    """The plate IMU's mean specific force and mean rate at rest (host/calrun/imuwindow.py: a stream that is running is listened to and left as it is;
    with none, it is asked for and stopped after), gravity's bias and gain removed by `cal`. A read can come back short: the listen ends at 50 ms of
    quiet (host/machine/realesp.py QUIET), and lines can be lost on the link (`lost`); which one cut REAL's probe read to 45 is in the refusal.
    `between`: called after each read (the tilt watch looks at the reads there: a move and back inside the window is seen, #541)."""
    texts, reads = read_texts(machine, between)
    return mean_rest(texts, cal, reads)


def gravity(machine, cal: imucal.Cal | None = None, between: Callable[[], None] | None = None) -> np.ndarray:
    """The plate IMU's mean specific force at rest, a unit vector in the sensor's frame (`rest`'s)."""
    return rest(machine, cal, between).f


def mean_rest(texts: list[str], cal: imucal.Cal | None = None, reads: list[tuple[int, int]] | None = None) -> Rest:
    """The unit mean of the IMU samples among `texts` (lines of the ESP), its bias and gain removed by `cal`, and their mean rate; Refused under MIN_SAMPLES."""
    ss = [s for s in (IM.parse(t, IM.RANGE) for t in texts) if s is not None]
    if len(ss) < MIN_SAMPLES:
        how = "" if reads is None else f" in {len(reads)} reads of {SECS} s (samples, lines lost: {reads})"
        raise Refused(f"{len(ss)} IMU samples{how} (≥ {MIN_SAMPLES} wanted): is the ESP's IMU there?")
    m = np.mean([s[0] for s in ss], axis=0)
    if cal is not None:
        m = cal.specific_force(m)
    return Rest(m / np.linalg.norm(m), np.mean([s[1] for s in ss], axis=0), ss[0][3], ss[-1][3])


def mean_gravity(
    texts: list[str], cal: imucal.Cal | None = None, reads: list[tuple[int, int]] | None = None
) -> np.ndarray:
    """The unit mean of the IMU samples among `texts` (lines of the ESP), its bias and gain removed by `cal`; Refused under MIN_SAMPLES."""
    return mean_rest(texts, cal, reads).f


STAMP_WRAP = 100.0  # s: the ESP's sample stamp wraps (host/sense/imumount.py parse)
