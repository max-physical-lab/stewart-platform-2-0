"""Kinematics: a local quadratic fit on the bridge's timestamps; it must not fit across gaps or repeated stamps."""
import pytest

from bench.lab_measure import Kinematics


def feed(k, pos, t0, t1, step, jitter=lambda i: 0):
    out, i = None, 0
    for t in range(t0, t1, step):
        out = k.sample(t + jitter(i), round(pos((t + jitter(i)) / 1e6)))
        i += 1
    return out


def test_fit_recovers_speed_and_acceleration_through_timestamp_jitter():
    k = Kinematics(360_000, 1)  # 1 count = 0.001 deg
    r = feed(k, lambda t: 1000 * (1000 * t + 500 * t * t), 1_000_000, 1_300_000, 2000, jitter=lambda i: (-300, 0, 300, 100)[i % 4])
    assert r is not None
    centre, v, a = r
    assert v == pytest.approx(1000 + 1000 * centre / 1e6, rel=0.03)
    assert a == pytest.approx(1000, rel=0.1)


def test_nonmonotonic_time_and_large_gap_do_not_create_fake_velocity():
    k = Kinematics(360, 1)
    assert feed(k, lambda t: 100 * t, 1_000_000, 1_020_000, 2000) is None  # window not yet full
    k.sample(1_100_000, 100)
    assert k.sample(1_100_000, 5) is None  # same stamp: window restarts
    assert k.sample(3_000_000, 20) is None  # long silence: window restarts
    k.reset()
    assert not k.samples
