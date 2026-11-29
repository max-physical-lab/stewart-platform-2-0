"""X68 on the crank rig (host/crankrig/crankmap.py): the per-sample acceleration bound, refused not smoothed (the same as host/legs/safety.py)."""

from __future__ import annotations

import numpy as np
import pytest

from host.accel_bound import A_FAIL_OBS
from host.crankrig.crankmap import A_LIM, Refused, cosine_accel, parse_start, traj_accel

TH0 = np.full(6, 16.0)


def test_a_five_degree_step_train_is_refused_with_the_largest_acceleration_and_where():
    traj = [[16.0 + 5.0 * (k % 2)] * 6 for k in range(10)]
    acc, k, leg = traj_accel(np.array(traj), 0.0084)
    assert acc > A_LIM
    with pytest.raises(Refused, match=r"traj acceleration 141,\d{3} deg/s² at sample 1 .*refused, not smoothed"):
        parse_start({"mode": "traj", "traj": traj, "dt": 0.0084, "peak": 600}, TH0)


def test_the_incident_step_from_rest_is_refused_at_the_observed_failure():
    one = [[16.0] * 6] + [[21.0] * 6] * 9
    acc, k, leg = traj_accel(np.array(one), 0.0084)
    assert acc >= A_FAIL_OBS and A_LIM == A_FAIL_OBS == 70833.0
    with pytest.raises(Refused, match=r"traj acceleration 70,8\d\d deg/s² at sample 0 .*refused, not smoothed"):
        parse_start({"mode": "traj", "traj": one, "dt": 0.0084, "peak": 600}, TH0)


def test_a_cosine_past_the_bound_is_refused_and_the_recorded_cosines_pass():
    with pytest.raises(Refused, match="acceleration .* refused, not smoothed"):
        parse_start({"mode": "arrive", "to": 17.0, "peak": 600}, TH0)
    assert cosine_accel(250.0, 10.0) < A_LIM
    parse_start({"mode": "roundtrip", "to": 26.0, "peak": 250.0}, TH0)
