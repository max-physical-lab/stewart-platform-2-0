"""The scenarios' machine (tests/test_g474c_scenarios.py): the C core (host/emu/world.py World) over six SERVO42D models
(balance/drive.py Drive, clocked) on the buses, with a crude shaft under each drive (a unit inertia: the plant's mechanics are not
what is tested), and its factory calibration.

The drives' reads are whole encoder counts (the sim does not quantize them; the real 0x31/0x35 do, and the C core can only see
counts)."""

from __future__ import annotations

from typing import NamedTuple

import numpy as np

N = 6


class Calibration(NamedTuple):
    """The factory's (controller-g474.md §6 step 3): each drive's 0x35 at pose 0 (motor rad), the crank angles a fall landed at."""

    abs_zero: np.ndarray
    land: np.ndarray


def cal_and_start(clocks, rng):
    """(abs0, calibration, theta0): the magnets' angles, what the factory measured (landing within the
    window), the shafts' start (lying at their landing)."""
    abs0 = np.linspace(0.3, 5.9, N)
    land_true = rng.uniform(-0.08, -0.02, N)
    cal = Calibration(abs0, land_true + rng.uniform(-0.08, 0.08, N))
    return abs0, cal, 16.0 * land_true
