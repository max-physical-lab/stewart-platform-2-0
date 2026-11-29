"""P1.14b2: every rig's move, script and stream is certified against host/accel_bound.py (the one rule, `within`). The crank-level admission
refuses what is over the cap and says where (the sample, the leg), and admits what is under it."""

import numpy as np
import pytest

from host import accel_bound
from host.refused import Refused
from host.crankplan import parse_start, size_run


def test_the_formulas_are_the_profiles_peaks():
    assert accel_bound.MIN_JERK_PEAK == pytest.approx(5.7735, abs=1e-4)
    t = np.linspace(0, 1, 200001)
    u2 = np.abs(60 * t * (1 - t) * (1 - 2 * t))  # host/plan.py's u'' over τ
    assert accel_bound.MIN_JERK_PEAK == pytest.approx(u2.max(), rel=1e-5)
    assert accel_bound.move_peak_accel(10.0, 1.0) == pytest.approx(accel_bound.MIN_JERK_PEAK * 10.0)
    # a cosine arrive of 90 deg at 600 deg/s: its duration is far·π/(2·peak) (crankmap.size_run), its peak acceleration 2·peak²/far
    dur = 90 * np.pi / (2 * 600)
    assert accel_bound.cosine_peak_accel(90, dur, 0.5) == pytest.approx(2 * 600**2 / 90, rel=1e-9)


def test_a_short_arrive_at_a_high_speed_is_refused_and_a_slow_one_admitted():
    th = np.full(6, 16.0)
    with pytest.raises(Refused, match="peak acceleration"):
        size_run(parse_start({"mode": "arrive", "to": 16.0 + 10.0, "peak": 300.0}, th), th)  # 2·300²/10 = 18,000 > 5,000
    ok = size_run(parse_start({"mode": "arrive", "to": 16.0 + 10.0, "peak": 100.0}, th), th)  # 2·100²/10 = 2,000: under
    assert ok > 0


def test_a_sampled_traj_with_a_spike_is_refused_where_the_spike_is():
    dt = 0.01
    th = np.full(6, 16.0)
    smooth = np.tile(16.0 + 2.0 * np.sin(np.linspace(0, 2 * np.pi, 200))[:, None], (1, 6))  # slow: admitted
    smooth[:2] = 16.0  # starts where the legs are
    parse_start({"mode": "traj", "to": 0, "peak": 600.0, "traj": smooth.tolist(), "dt": dt}, th)
    spiky = smooth.copy()
    spiky[100, 3] += 2.0  # a 2-deg blip in one sample: 2 / 0.01² = 20,000 deg/s² on leg 3
    with pytest.raises(Refused, match=r"sample 99 leg 3|sample 100 leg 3"):
        parse_start({"mode": "traj", "to": 0, "peak": 600.0, "traj": spiky.tolist(), "dt": dt}, th)
