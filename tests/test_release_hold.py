"""#297: a released drive's gearbox holds the plate (hw/params.py HOLD, measured on REAL 12-05 e5-1205b: every leg still after its
backlash's step, creeping ≤ 7e-4 °/s), and hold=0 is the free fall the contact proxies are verified on (evals/collapse.py)."""

import numpy as np
import pytest

from evals.collapse import put
from plant.plant import Plant
from space.scene import home_pose
from space.trajectory import place

POSES = {
    "home": [0, 0, 0, 0, 0, 0],
    "yaw+15": [0, 0, 0, 0, 0, 15.0],
}  # (yaw +15°: the measured bound's own pose, its largest load)


def _released(off, **kw) -> np.ndarray:
    """deg each crank moved over 1 s, released at rest at home + off."""
    p = Plant(ball=None, powered=False, **kw)
    put(p, place([home_pose() + np.asarray(off, float)])[0])
    q0 = p.cranks()[0].copy()
    p.run(p.s + 10_000)
    return np.degrees(p.cranks()[0] - q0)


@pytest.mark.parametrize("name", POSES)
def test_a_released_platform_is_held_by_its_gearbox(name):
    assert np.abs(_released(POSES[name])).max() < 0.01  # deg in 1 s (2026-12-05: ≤ 0.0004; free: 12°)


def test_without_the_hold_it_falls():
    assert np.abs(_released(POSES["home"], hold=0.0)).max() > 5.0  # deg in 1 s (2026-12-05: 11.7)
