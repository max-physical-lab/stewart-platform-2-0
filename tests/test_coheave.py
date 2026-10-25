"""catching/coheave.py: the heave's depth against the tilt the first contact asks."""

import numpy as np

from catching.coheave import TOL, floor, hold_cap, room


class _Z:
    """A heave: z0 mm falling at v mm/s from t0 (only .at(t) is read)."""

    def __init__(self, z0, v=0.0, t0=0.0):
        self.z0, self.v, self.t0 = z0, v, t0

    def at(self, t, d=0):
        return self.z0 + self.v * max(t - self.t0, 0.0) if d == 0 else self.v


def _cap_of_z(P: np.ndarray) -> np.ndarray:
    """A cap that rises 0.5°/mm of plate height from 0 at z = 0 to 8° (the shield's shape below its plateau)."""
    return np.clip(0.5 * P[:, 2], 0.0, 8.0)


def test_floor_is_the_lowest_height_that_allows_the_aim():
    for need in (2.0, 4.0, 6.0):
        fl = floor(_cap_of_z, (0.0, 0.0), need, 40.0)
        assert fl is not None and abs(fl - (2.0 * (need - TOL))) < 1.25 + 1e-9  # (on the 1.25 mm steps)
        assert _cap_of_z(np.array([[0, 0, fl, 0, 0, 0.0]]))[0] >= need - TOL
    assert floor(_cap_of_z, (0.0, 0.0), 8.0, 10.0) is None  # no height up to 10 mm gives 8°
    assert floor(_cap_of_z, (0.0, 0.0), 12.0, 40.0) is not None  # (an aim past the table's 8° asks 8°)


def test_hold_cap_reads_the_plate_as_it_descends_through_the_hold():
    still = _Z(10.0)
    assert hold_cap(_cap_of_z, (0.0, 0.0), still, 0.5) == 5.0
    down = _Z(10.0, -500.0, 0.3)  # at −500 mm/s from 0.3 s on: 5 mm over the 10 ms hold
    assert hold_cap(_cap_of_z, (0.0, 0.0), down, 0.3) < hold_cap(_cap_of_z, (0.0, 0.0), still, 0.3)
    assert room(_cap_of_z, (0.0, 0.0), still, 0.5, 4.0) == 1.0  # 5° of cap against a 4° aim
    assert room(_cap_of_z, (0.0, 0.0), still, 0.5, 20.0) == 5.0 - 8.0  # (an aim past the table's 8° asks 8°)


def test_depth_is_off_by_default():
    from host.catchspec import CatchSpec

    assert not CatchSpec().depth
