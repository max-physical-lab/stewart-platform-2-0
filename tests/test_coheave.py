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


def test_a_throw_replans_shallower_where_the_tilt_is_short_and_stays_within_the_limits():
    """vh 500 ψ 90 golf from 100 mm: the first touch's cushion leaves the plate where the shield's cap is under the aim; with `depth` the heave is
    planned again in a shallower band (counted), the trial raises nothing and breaks no drive limit."""
    from catching.frontier import trial

    c = {"ball": "golf", "h": 100.0, "r": 0.0, "phi": 0.0, "i": 1, "seed": 11, "de": 0.0, "mu": 1.0, "cd": 1.0, "latency": 0.02, "noise_px": 0.5,
         "level": [0.02, -0.01], "vh": 500.0, "psi": 90.0, "spec": {}}
    m = trial(("default", c))
    assert "error" not in m, m.get("error")
    assert m["counts"]["heave_depth_tried"] > 0 and m["counts"]["heave_depth_taken"] <= m["counts"]["heave_depth_tried"]
    assert not m["violated"]
    assert trial(("default", {**c, "spec": {"depth": 0.0}}))["counts"]["heave_depth_tried"] == 0  # (off: the plan is the one it was)


def test_depth_is_on_by_default():
    from host.catchspec import CatchSpec

    assert CatchSpec().depth  # (paired n 1792: +7.2 [+5.8, +8.7], docs/catching-frontier.md §4)
