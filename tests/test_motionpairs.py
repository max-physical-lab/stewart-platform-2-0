"""The sensor join never invents a future attitude or silently loses a gyro."""

import pytest
from scipy.spatial.transform import Rotation

from host.sense.motionpairs import MotionPairs


def join(**kw):
    args = dict(lag=0.05, max_attitude_gap=0.2, max_gyro_gap=0.2, max_wait=0.5, max_attitudes=5, max_gyros=5)
    return MotionPairs(**(args | kw))


def q(deg):
    return Rotation.from_euler("z", deg, degrees=True).as_quat()


def test_interleaved_sources_wait_for_future_attitude_and_keep_every_gyro():
    j = join()
    assert j.attitude(1.0, q(0), 10.0) == []
    assert j.gyro(1.10, [1, 2, 3], 10.1) == []
    assert j.gyro(1.15, [4, 5, 6], 10.11) == []
    out = j.attitude(1.10, q(90), 10.12)
    assert [p.t for p in out] == [1.10, 1.15]
    assert Rotation.from_quat(out[0].attitude).as_euler("xyz", degrees=True)[2] == pytest.approx(45)
    assert Rotation.from_quat(out[1].attitude).as_euler("xyz", degrees=True)[2] == pytest.approx(90)
    assert [p.gyro.tolist() for p in out] == [[1, 2, 3], [4, 5, 6]]
    assert j.invalid is None


def test_attitudes_arrive_first_and_exact_endpoint_needs_no_extrapolation():
    j = join()
    j.attitude(1.0, q(0), 3.0)
    j.attitude(1.1, q(90), 3.01)
    p = j.gyro(1.15, [0, 0, 1], 3.02)[0]
    assert (Rotation.from_quat(p.attitude).inv() * Rotation.from_quat(q(90))).magnitude() == pytest.approx(0)
    assert j.gyro(1.2, [0, 0, 1], 3.03) == []
    assert len(j.gyros) == 1


@pytest.mark.parametrize("source", ["gyro", "attitude"])
@pytest.mark.parametrize("delta", [0.0, -0.01])
def test_duplicate_or_out_of_order_source_invalidates(source, delta):
    j = join()
    fn = j.gyro if source == "gyro" else j.attitude
    value = [0, 0, 0] if source == "gyro" else q(0)
    fn(1.0, value, 1.0)
    fn(1.0 + delta, value, 1.01)
    assert j.invalid == source + "_order"
    assert j.advance(1.02) == []


def test_gyro_gap_and_missing_attitude_bracket_are_explicit():
    j = join()
    j.gyro(1.0, [0, 0, 0], 1.0)
    j.gyro(1.3, [0, 0, 0], 1.01)
    assert j.invalid == "gyro_gap"
    k = join()
    k.attitude(1.0, q(0), 1.0)
    k.gyro(1.0, [0, 0, 0], 1.01)
    assert k.invalid == "attitude_gap"


def test_deadline_is_receipt_horizon_not_sample_clock_and_cannot_be_revived():
    j = join(max_wait=0.3)
    j.attitude(100.0, q(0), 1.0)
    j.gyro(100.1, [0, 0, 1], 1.1)
    assert j.advance(1.4) == []
    assert j.invalid is None
    assert j.attitude(100.1, q(90), 1.40001) == []
    assert j.invalid == "deadline"
    assert len(j.gyros) == 1


def test_attitude_and_gyro_capacity_never_silently_evict():
    a = join(max_attitudes=2)
    for i in range(3):
        a.attitude(1 + i * 0.1, q(i), i)
    assert a.invalid == "attitude_overrun"
    assert len(a.attitudes) == 2
    g = join(max_gyros=2, max_wait=10)
    for i in range(3):
        g.gyro(1 + i * 0.1, [0, 0, i], i)
    assert g.invalid == "gyro_overrun"
    assert len(g.gyros) == 2


def test_history_is_pruned_only_after_the_gyro_has_been_paired():
    j = join(max_attitudes=2, lag=0)
    j.attitude(1, q(0), 1)
    j.attitude(1.1, q(10), 1.1)
    assert len(j.gyro(1.1, [0, 0, 0], 1.15)) == 1
    assert len(j.attitudes) == 1
    assert j.attitude(1.2, q(20), 1.2) == []
    assert j.invalid is None


def test_bad_values_and_backwards_receipt_explicitly_invalidate():
    j = join()
    j.gyro(1.0, [0, "bad", 0], 1.0)
    assert j.invalid == "gyro_invalid"
    k = join()
    k.attitude(1, [0, 0, 0, 0], 1)
    assert k.invalid == "attitude_invalid"
    tiny = join()
    tiny.attitude(1, [1e-300, 0, 0, 0], 1)
    assert tiny.invalid == "attitude_invalid"
    h = join()
    h.advance(3)
    h.advance(2)
    assert h.invalid == "receipt_order"
