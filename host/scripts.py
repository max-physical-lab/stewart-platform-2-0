"""Scripted runs for the host (control page Script mode): web/sim/scenarios.js
in Python. name -> Script(label, trajectory(t) -> pose [mm, deg] relative to
home, duration s, disturb(t) -> wrench on the platform (N, N·m about its
center, world frame) or None). The host streams the trajectory as it is
(host/host.py Follow); a disturbance is the simulated world's (balance/plant.py
`wrench`), not the host's. push*: hold home and take a hand-sized push
(10 N sideways / 0.5 N·m tilt) for 0.5 s, then let go.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np


def _smooth(u: float) -> float:
    return 0.0 if u <= 0 else 1.0 if u >= 1 else u * u * (3 - 2 * u)


def _move(to, T: float):
    return lambda t: np.asarray(to, float) * _smooth(t / T)


def _sine(amp, f: float):  # faded in over its first period (no velocity step at t = 0)
    return lambda t: np.asarray(amp, float) * _smooth(t * f) * np.sin(2 * np.pi * f * t)


def _step(w, t0: float, t1: float):
    return lambda t: np.asarray(w, float) if t0 <= t < t1 else None


HOME = lambda t: np.zeros(6)  # noqa: E731


@dataclass(frozen=True)
class Script:
    label: str
    trajectory: Callable[[float], np.ndarray]
    duration: float
    disturb: Callable[[float], np.ndarray | None] | None = None


SCRIPTS = {
    "hold": Script("stand still at home", HOME, 0.3),
    "heave": Script("rise 20 mm in 0.5 s", _move([0, 0, 20, 0, 0, 0], 0.5), 0.8),
    "tilt": Script("roll 12°, pitch −8° in 0.5 s", _move([0, 0, 0, 12, -8, 0], 0.5), 0.8),
    "sway": Script("1 Hz sine: x 15, z 8 mm, pitch 6°, yaw 10°", _sine([15, 0, 8, 0, 6, 10], 1), 3),
    "fast": Script("3 Hz sine: z 15 mm, roll 8° (at the drive limit)", _sine([0, 0, 15, 8, 0, 0], 3), 2),
    "push": Script("10 N sideways push for 0.5 s", HOME, 1, _step([10, 0, 0, 0, 0, 0], 0.1, 0.6)),
    "pushTilt": Script("0.5 N·m tilting push for 0.5 s", HOME, 1, _step([0, 0, 0, 0.5, 0, 0], 0.1, 0.6)),
}
