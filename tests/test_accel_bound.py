"""X68: the crank rig admission (host/crankrig/crankmap.py) refuses a run whose per-sample crank acceleration is past the cap (host/accel_bound.py, host/crankrig/crankmap.py)."""

from __future__ import annotations

import numpy as np
import pytest

from host.crankrig.crankmap import Refused, parse_start

TH0 = np.full(6, 16.0)


# X68: the per-sample acceleration bound (A_LIM 5,000 deg/s² crank: the user's cap; the transmission slips from 6,000, host/accel_bound.py)
def _step_train(n=10, step=5.0, dt=0.0084, th0=16.0):
    """±5° steps, one per 8.4 ms sample, reversing each time: the corner of the X68 step test (595 deg/s, reversed each sample)."""
    return {"mode": "traj", "traj": [[th0 + step * (k % 2)] * 6 for k in range(n)], "dt": dt, "peak": 600}


def test_a_five_degree_step_train_is_refused_with_the_largest_acceleration_and_where():
    from host.crankrig.crankmap import A_LIM, traj_accel

    st = _step_train()
    acc, k, leg = traj_accel(np.array(st["traj"]), st["dt"])
    assert acc == pytest.approx(2 * (5.0 / 0.0084) / 0.0084, rel=1e-6) and acc > A_LIM
    with pytest.raises(Refused, match=r"traj acceleration 141,\d{3} deg/s² at sample 1 .*refused, not smoothed"):
        parse_start(st, TH0)


def test_the_incident_step_from_rest_is_refused():
    """The X68 incident: one 5° step from rest (then held), 595 deg/s in one 8.4 ms sample = 70,862 deg/s²: leg 0 slipped 29.5°."""
    from host.accel_bound import A_LIM
    from host.crankrig.crankmap import traj_accel

    one = [[16.0] * 6] + [[21.0] * 6] * 9
    acc, _k, _leg = traj_accel(np.array(one), 0.0084)
    assert acc == pytest.approx(5.0 / 0.0084 / 0.0084, rel=1e-6) and acc > A_LIM
    with pytest.raises(Refused, match=r"traj acceleration 70,8\d\d deg/s² at sample 0 .*refused, not smoothed"):
        parse_start({"mode": "traj", "traj": one, "dt": 0.0084, "peak": 600}, TH0)


def test_the_cap_is_the_clean_level_under_the_lowest_slip():
    from host.accel_bound import A_CLEAN_OBS, A_LIM, A_MOTOR_BOUND, A_SLIP_OBS, within

    assert A_LIM == A_CLEAN_OBS == 5000.0 < A_SLIP_OBS < A_MOTOR_BOUND
    assert within(5000.0) and not within(5000.1) and not within(A_SLIP_OBS)


def test_the_z_pulses_at_the_cap_pass_and_the_slip_level_is_refused():
    """The 2026-11-29 camera-judged z-pulses: V 150 deg/s, A = 2V²/a. a = 9° is 5,000 (clean) and runs; a = 7.5° is 6,000 (slipped): refused."""
    parse_start({"mode": "roundtrip", "to": 16.0 + 9.0, "peak": 150.0}, TH0)
    with pytest.raises(Refused, match=r"roundtrip acceleration 6,000 deg/s² .*refused, not smoothed"):
        parse_start({"mode": "roundtrip", "to": 16.0 + 7.5, "peak": 150.0}, TH0)


def test_a_cosine_past_the_bound_is_refused_and_the_w_runs_pass():
    from host.crankrig.crankmap import A_LIM, cosine_accel

    with pytest.raises(Refused, match="acceleration .* refused, not smoothed"):
        parse_start({"mode": "arrive", "to": 17.0, "peak": 600}, TH0)  # 1° at 600 deg/s: 2·600²/1 = 720,000 deg/s²
    # recorded cosines under the cap run (their own amplitudes and peaks); 250 deg/s over 10° (12,500 deg/s², a W-C run) is now refused
    for amp, peak in ((87.4, 9.5), (62.0, 60.0), (3.6, 60.0), (34.8, 150.0)):
        assert cosine_accel(peak, amp) < A_LIM
        parse_start({"mode": "roundtrip", "to": 16.0 + amp, "peak": peak}, TH0)
    assert cosine_accel(250.0, 10.0) > A_LIM
    with pytest.raises(Refused, match="acceleration 12,500 deg/s²"):
        parse_start({"mode": "roundtrip", "to": 26.0, "peak": 250.0}, TH0)
