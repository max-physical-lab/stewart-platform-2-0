"""Kinematics must use actual timestamps and expose missing or discontinuous data."""
import pytest

from bench.lab_measure import Kinematics


def test_velocity_and_acceleration_on_uneven_samples():
    k = Kinematics(360, 1)
    assert k.sample(1_000_000, 0) == (None, None)
    v1, a1 = k.sample(1_100_000, 10)
    v2, a2 = k.sample(1_300_000, 50)
    assert v1 == pytest.approx(100) and a1 is None
    assert v2 == pytest.approx(200)
    assert a2 == pytest.approx(100 / 0.15)


def test_nonmonotonic_time_and_large_gap_do_not_create_fake_velocity():
    k = Kinematics(360, 1)
    k.sample(1_000_000, 0)
    assert k.sample(1_000_000, 5) == (None, None)
    assert k.sample(2_000_000, 20) == (None, None)
    assert k.sample(2_100_000, 30)[0] == pytest.approx(100)
    k.reset()
    assert k.sample(2_200_000, 50) == (None, None)
