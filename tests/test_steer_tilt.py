"""catching/steer.py: a tilt past TILT_MAX fails the rate check (past the unit disk it raised in asin: a replan cut
from a ramp mid-way overshot to |n| 1.66 on a 4 m drop)."""

from typing import Any

from catching.steer import SteerCatch
from catching.traj import Path


def test_a_tilt_past_tilt_max_is_refused_not_raised():
    c: Any = SteerCatch.__new__(SteerCatch)
    c.slid, c.xs, c.ys = None, None, None
    tilt = (Path(0.0, 0.0).to(0.5, (1.5, 0, 0)), Path(0.0, 0.0).cruise(0.5), Path(0.0, 0.0).cruise(0.5))
    assert c._rates_ok(tilt, 0.0, 0.5, Path(25.0, 0.0).cruise(0.5)) is False


def test_a_tilt_just_past_tilt_max_is_refused():
    from catching.steer import TILT_MAX
    c: Any = SteerCatch.__new__(SteerCatch)
    c.slid, c.xs, c.ys = None, None, None
    still = Path(0.0, 0.0).cruise(0.5)
    over = (Path(0.0, 0.0).to(0.5, (1.05 * TILT_MAX, 0, 0)), still, still)
    assert c._rates_ok(over, 0.0, 0.5, Path(25.0, 0.0).cruise(0.5)) is False
