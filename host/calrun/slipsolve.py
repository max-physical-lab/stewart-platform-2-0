"""The rest pose and its tilt residual (pure: no hub, no link): the IMU's gravity against the vertical the FK of the encoders' reads gives.

The one number the IMU's checks read (the tilt watch host/calrun/tiltwatch.py, the camera guard's veto host/calrun/slipguard.py, the whole-turn judge
host/calrun/restwindow.py): `tilt_rms`, in degrees over the noise's scale (`Obs.weight`). The slip solver that named legs from it is retired (#958): the
IMU only detects, the board's vision calibration is the one truth."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np

from host.cal import imucal

CLEAN_DEG = 1.0  # the reads fit as they are: rms tilt at most this (the holds' floor: median 0.33°, p99 0.77°, max 0.88° over 370 holds, 12-05 and 12-11, stored imu calibration)
SIGMA_DEG = 0.4  # one pose's tilt noise (rms; the holds' floor: median 0.33°)
MODEL_REL = 0.10  # the FK's error grows with the plate's tilt (CAD legs, backlash, the mount): a fraction of it, rms. REAL 12-11 case A, seven poses of a known
# one-leg slip, tilts 1-16°: the true explanation's residual 0.23-2.37° (0.06-0.18 of the tilt, median 0.075); the holds' floor (tilt ≤ 12°) is the part under SIGMA_DEG


@dataclass(frozen=True)
class Obs:
    """One rest pose: the encoders' reads (crank rad, calibrated) and the IMU's gravity in the plate's frame (`imucal.Cal.A @ f`, unit)."""

    q: np.ndarray
    g: np.ndarray

    @property
    def weight(self) -> float:
        """This pose's tolerance against a pose at rest near home: the noise and the model's error that grows with the tilt (SIGMA_DEG, MODEL_REL)."""
        tilt = math.degrees(math.acos(float(np.clip(self.g[2], -1.0, 1.0))))
        return math.hypot(SIGMA_DEG, MODEL_REL * tilt) / SIGMA_DEG

    @staticmethod
    def of(cal: imucal.Cal, q, f) -> Obs:
        """From the sensor-frame unit gravity `f` (host/calrun/imuturn.py `gravity`)."""
        return Obs(np.asarray(q, float), cal.A @ np.asarray(f, float))


def _corrected(q, legs: tuple[int, ...], d) -> np.ndarray:
    out = np.asarray(q, float).copy()
    out[list(legs)] += d
    return out


def tilt_rms(ik, cal: imucal.Cal, obs: list[Obs], legs: tuple[int, ...] = (), d=()) -> float:
    """The rms (deg, each pose's angle over its weight: at the noise's scale) over `obs` of the angle between the vertical the FK of the reads
    (legs `legs` moved by `d`) gives and gravity; inf: a pose does not close."""
    acc = 0.0
    for o in obs:
        try:
            v = imucal.plate_vertical(ik, cal.up, _corrected(o.q, legs, d))
        except ValueError:
            return math.inf
        acc += (imucal.angle_deg(v, o.g) / o.weight) ** 2
    return math.sqrt(acc / len(obs))
