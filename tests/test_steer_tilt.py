"""catching/steer.py: a tilt past TILT_MAX (|n| over the xy plane: hypot, not each axis) fails the rate check (past the
unit disk it raised in asin: a replan cut from a ramp mid-way overshot to |n| 1.66 on a 4 m drop); one just under passes
it; the commanded tilt is clamped to TILT_MAX, its direction kept."""

import math
from typing import Any

import numpy as np
import pytest

from catching.oracle import path_until
from catching.steer import RAMP, TILT_MAX, SteerCatch, capped
from catching.traj import Path

HEAVE = Path(25.0, 0.0).cruise(0.5)


def _steer() -> Any:
    c: Any = SteerCatch.__new__(SteerCatch)
    c.slid, c.xs, c.ys, c.u_after, c.aim, c.stats = None, None, None, [], None, {}
    return c


def _tilt(nx: float, ny: float) -> tuple:
    return (Path(0.0, 0.0).to(0.5, (nx, 0, 0)), Path(0.0, 0.0).to(0.5, (ny, 0, 0)), Path(0.0, 0.0).cruise(0.5))


def test_a_tilt_past_the_unit_disk_is_refused_not_raised():
    assert _steer()._rates_ok(_tilt(1.5, 0.0), 0.0, 0.5, HEAVE) is False


def test_tilt_max_is_on_the_normal_not_each_axis():
    c = _steer()
    assert c._rates_ok(_tilt(1.05 * TILT_MAX, 0.0), 0.0, 0.5, HEAVE) is False
    d = 0.8 * TILT_MAX  # each axis under, the diagonal over (1.13 TILT_MAX)
    assert c._rates_ok(_tilt(d, d), 0.0, 0.5, HEAVE) is False
    assert c._rates_ok(_tilt(0.99 * TILT_MAX, 0.0), 0.0, 0.5, HEAVE) is True


def test_the_command_is_clamped_to_tilt_max_its_direction_kept():
    nx, ny, clamped = capped(0.8 * TILT_MAX, 0.8 * TILT_MAX)
    assert clamped and math.hypot(nx, ny) == pytest.approx(TILT_MAX, rel=1e-12) and nx == pytest.approx(ny)
    assert capped(0.5 * TILT_MAX, -0.3 * TILT_MAX) == (0.5 * TILT_MAX, -0.3 * TILT_MAX, False)


def test_the_ease_back_to_level_is_checked_too(monkeypatch):
    """At a 4° cap (where it was measured: at 8° a ±cap ramp in 40 ms is past the cranks' rate, both eases fail)."""
    TILT_MAX = math.sin(math.radians(4.0))
    monkeypatch.setattr("catching.steer.TILT_MAX", TILT_MAX)
    monkeypatch.setattr("catching.steer.DRIVE", False)  # (the tilt bound alone: the drives refuse this ease over RAMP/2 too)
    c = _steer()
    still = Path(0.0, 0.0).cruise(1.0)
    ramp = Path(-TILT_MAX, 0.0).to(0.04, (TILT_MAX, 0, 0))  # a fast −max→+max ramp, cut mid-way
    eased = path_until(ramp, 0.02).to(0.02 + RAMP, (0, 0, 0))
    assert max(abs(eased.at(s)) for s in np.arange(0.02, 0.02 + RAMP, 1e-4)) > 1.4 * TILT_MAX  # over RAMP: overshoots
    c.tilt = (ramp, still, still)
    c._level(0.02, HEAVE)
    assert c.tilt is not None and max(p.t for p in c.tilt) == pytest.approx(0.02 + RAMP / 2)  # so over RAMP/2
    assert max(abs(c.tilt[0].at(s)) for s in np.arange(0.02, 0.02 + RAMP / 2, 1e-4)) <= TILT_MAX
