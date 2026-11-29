"""Scripted runs for the host (control page Script mode): web/sim/scenarios.js
in Python. name -> Script(label, trajectory(t) -> offset [mm, deg] added to
where the host's move home ends (ScriptRun; host/live.py plans it to
motion_space.json's home, Plant.home), duration s, push (wrench, t0, t1) or
None: a wrench on the platform
(N, N·m about its center, world frame: it does not turn with the plate)
from t0 to t1 s into the script). The host streams the trajectory as it is
(no shaping, no gate: the scripts are written inside the drives' limits
and the motion space: the same numbers as web/sim/scenarios.js, which
tests/test_space.py pins them to (frozen: tests/fixtures/js/scenarios.json); tests/test_space_assets.py walks them);
a push is the simulated world's (balance/plant.py `wrench`), not the host's.
push*: hold home and take a hand-sized push (10 N sideways / 0.5 N·m tilt)
for 0.5 s, then let go.

ScriptRun is the host mode that runs one: a planned move home first, so the
script starts from home whatever the setpoint was.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

import numpy as np

from balance.kin import ZERO


def smoothstep(u: float) -> float:
    return 0.0 if u <= 0 else 1.0 if u >= 1 else u * u * (3 - 2 * u)


def _move(to, T: float):
    return lambda t: np.asarray(to, float) * smoothstep(t / T)


def _sine(amp, f: float):  # faded in over its first period (no velocity step at t = 0)
    return lambda t: np.asarray(amp, float) * smoothstep(t * f) * np.sin(2 * np.pi * f * t)


AT_ZERO = lambda t: ZERO.copy()


@dataclass(frozen=True)
class Script:
    label: str
    trajectory: Callable[[float], np.ndarray]
    duration: float
    push: tuple[tuple, float, float] | None = None


SCRIPTS = {
    "hold": Script("stand still at home", AT_ZERO, 0.3),
    "heave": Script("rise 20 mm in 0.5 s", _move([0, 0, 20, 0, 0, 0], 0.5), 0.8),
    "tilt": Script("roll 12°, pitch −8° in 0.5 s", _move([0, 0, 0, 12, -8, 0], 0.5), 0.8),
    "sway": Script("1 Hz sine: x 15, z 8 mm, pitch 6°, yaw 10°", _sine([15, 0, 8, 0, 6, 10], 1), 3),
    "fast": Script("3 Hz sine: z 15 mm, roll 8° (at the drive limit)", _sine([0, 0, 15, 8, 0, 0], 3), 2),
    "push": Script("10 N sideways push for 0.5 s", AT_ZERO, 1, ((10, 0, 0, 0, 0, 0), 0.1, 0.6)),
    "pushTilt": Script("0.5 N·m tilting push for 0.5 s", AT_ZERO, 1, ((0, 0, 0, 0.5, 0, 0), 0.1, 0.6)),
}


class ScriptRun:
    """Host mode: `home_plan` (a planned move home, host/plan.py), then the
    script, from host time t0 on (the tick it takes over), as offsets from
    the plan's end: wherever the host puts home, the script runs about it."""

    def __init__(self, name: str, home_plan, t0: float):
        self.name, self.script, self.home, self.t0 = name, SCRIPTS[name], home_plan, t0

    def elapsed(self, t: float) -> float:
        """s into the script itself (negative while going home)."""
        return t - self.t0 - self.home.T

    def pose(self, t: float, host) -> np.ndarray:
        s = self.elapsed(t)
        return self.home(t - self.t0) if s < 0 else self.home.end + self.script.trajectory(min(s, self.script.duration))
