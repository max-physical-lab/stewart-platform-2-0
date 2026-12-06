"""The agent page's simulated scenarios (host/session/simulate.py, `twin.simulate(name)`): name -> Script(label, trajectory(t) -> offset [mm, deg]
added to where the host's move home ends (ScriptRun; simulate plans it to motion_space JSON's home, Plant.home), duration s, push (wrench, t0, t1)
or None: a wrench on the platform (N, N·m about its center, world frame: it does not turn with the plate) from t0 to t1 s into the scenario).
The host streams the trajectory as it is (no shaping, no gate: the scenarios are written inside the drives' limits and the motion space, which
tests/test_space.py pins them to (frozen: tests/fixtures/js/scenarios.json); tests/test_space_assets.py walks them); a push is the simulated
world's (plant/plant.py `wrench`), not the host's. push*: hold home and take a hand-sized push (10 N sideways / 0.5 N·m tilt) for 0.5 s, then let go.

They are not what the served machine runs: that is a saved routine (host/routines, host/served/routinerun.py). ident/suite.py streams them too.
"""

from __future__ import annotations

import numpy as np

from core.profile import smoothstep
from host.rules.scriptmath import Script


def _move(to, T: float):
    return lambda t: np.asarray(to, float) * smoothstep(t / T)


def _sine(amp, f: float):  # faded in over its first period (no velocity step at t = 0)
    return lambda t: np.asarray(amp, float) * smoothstep(t * f) * np.sin(2 * np.pi * f * t)


AT_ZERO = lambda t: np.zeros(6)  # the offset 0 at every t: stand at home (not host.cal.calibrate.HOME, the home pose)


SCENARIOS: dict[str, Script] = {
    "hold": Script("stand still at home", AT_ZERO, 0.3),
    "heave": Script("rise 20 mm in 0.5 s", _move([0, 0, 20, 0, 0, 0], 0.5), 0.8),
    "tilt": Script("roll 12°, pitch −8° in 0.5 s", _move([0, 0, 0, 12, -8, 0], 0.5), 0.8),
    "sway": Script("1 Hz sine: x 15, z 8 mm, pitch 6°, yaw 10°", _sine([15, 0, 8, 0, 6, 10], 1), 3),
    "fast": Script("3 Hz sine: z 15 mm, roll 8° (at the drive limit)", _sine([0, 0, 15, 8, 0, 0], 3), 2),
    "push": Script("10 N sideways push for 0.5 s", AT_ZERO, 1, ((10, 0, 0, 0, 0, 0), 0.1, 0.6)),
    "pushTilt": Script("0.5 N·m tilting push for 0.5 s", AT_ZERO, 1, ((0, 0, 0, 0.5, 0, 0), 0.1, 0.6)),
}
