"""Verify references independently against numerical derivatives."""
import pytest

from bench.lab_trajectory import reference


@pytest.mark.parametrize("profile", ["sine", "step", "sweep"])
@pytest.mark.parametrize("t", [0.3, 1.5, 3.7])
def test_reference_derivatives(profile, t):
    cfg = {"profile": profile, "center": 2, "amplitude": 3, "omega": 2, "omega_end": 5,
           "duration": 4, "rise": 1, "fall": 1}
    dt = 0.0001
    before = reference(t - dt, cfg)
    at = reference(t, cfg)
    after = reference(t + dt, cfg)
    assert at[1] == pytest.approx((after[0] - before[0]) / (2 * dt), rel=1e-5, abs=1e-5)
    assert at[2] == pytest.approx((after[1] - before[1]) / (2 * dt), rel=1e-5, abs=1e-5)


def test_smooth_start_and_end():
    cfg = {"profile": "sweep", "center": 2, "amplitude": 3, "omega": 2, "omega_end": 5,
           "duration": 4, "rise": 1, "fall": 1}
    assert reference(0, cfg)[:2] == (2, 0)
    assert reference(4, cfg)[:2] == (2, 0)
