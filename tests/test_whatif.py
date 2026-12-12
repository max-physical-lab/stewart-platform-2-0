"""plant/whatif.py set_servo: the delay factor reaches the drives whichever way they are timed."""

import numpy as np
import pytest

from plant.plant import Plant
from plant.whatif import set_servo


def onset(clocks, td: float) -> tuple[float, float]:
    """(s from an F5 to the first crank motion, the fitted delay) with the delay × `td`."""
    p = Plant(ball=None, clocks=clocks)
    set_servo(p, td=td)
    q0 = p.cranks()[0].copy()
    p.f5(p.ratio * np.full(p.n, 0.2), 1000, 0)
    while p.t < 0.2 and np.abs(p.cranks()[0] - q0).max() < 1e-4:
        p.step()
    return p.t, p.servo_p["td"]


@pytest.mark.parametrize("clocks", [None, [(0.995e-3, 0.0)] * 6], ids=["lumped", "clocked"])
def test_the_delay_factor_delays_the_first_motion(clocks):
    at1, td = onset(clocks, 1.0)
    at4, _ = onset(clocks, 4.0)
    assert at4 - at1 == pytest.approx(3 * td, abs=2e-3)  # (a tick of quantisation)
