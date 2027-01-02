"""The scenarios' machine (tests/test_g474c_scenarios.py): the C core (hwc/motor/emu/world.py World) over six SERVO42D models
(hwc/motor/emu/drive.py Drive, clocked) on the buses, with a crude shaft under each drive (a unit inertia: the plant's mechanics are not
what is tested), and its factory calibration.

The drives' reads are whole encoder counts (the sim does not quantize them; the real 0x31/0x35 do, and the C core can only see
counts)."""

from __future__ import annotations

from typing import NamedTuple

import numpy as np

from host.emu.corebuild import build_of
from hwc.motor.emu import lib as c

N = 6


class Calibration(NamedTuple):
    """The factory's (controller-g474.md §6 step 3): each drive's 0x35 at pose 0 (motor rad), the crank angles a fall landed at."""

    abs_zero: np.ndarray
    land: np.ndarray


def cal_and_start(clocks, rng, machine: str = "stewart"):
    """(abs0, calibration, theta0): the magnets' angles, what the factory measured (landing within the
    window), the shafts' start (lying at their landing)."""
    m = c.machine(build_of(machine))
    abs0 = np.linspace(0.3, 5.9, m.n)
    land_true = rng.uniform(-0.08, -0.02, m.n)
    cal = Calibration(abs0, land_true + rng.uniform(-0.08, 0.08, m.n))
    return abs0, cal, np.array(m.ratio) * land_true
