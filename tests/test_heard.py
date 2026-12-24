"""host/session/heard.py: the setpoints heard of, put in the order of their times, and the one in force at a time. A time the setpoint is not known for has
none: a pose of another time is never given for it."""

from collections import deque

import numpy as np
import pytest

from control.estimator import HISTORY
from host.session import heard

P = 1 / 800  # s between two ticks


def _pose(t: float) -> np.ndarray:
    return np.array([0.0, 0.0, 30.0, 40.0 * t, -10.0 * t, 0.0])


def _ticks(*ns: int) -> list[tuple[float, np.ndarray]]:
    return [(1.0 + n * P, _pose(n * P)) for n in ns]


def _roll(ticks: deque, n: float) -> float | None:
    got = heard.at(ticks, 1.0 + n * P, P)
    return None if got is None else float(got[3]) / 40.0 / P


def test_whatever_the_order_ticks_come_in_the_history_is_the_same():
    one, other = deque(), deque()
    heard.hear(one, _ticks(*range(32)), P)
    heard.hear(other, _ticks(15, 31), P)  # (the telemetry's, first)
    heard.hear(other, _ticks(*range(16, 32)), P)
    heard.hear(other, _ticks(*range(16)), P)
    assert [t for t, _ in one] == [t for t, _ in other] == [t for t, _ in _ticks(*range(32))]
    assert all(np.array_equal(a, b) for (_, a), (_, b) in zip(one, other, strict=True))


def test_a_tick_heard_of_twice_is_kept_once_though_its_time_was_mapped_a_little_apart():
    ticks: deque = deque()
    heard.hear(ticks, _ticks(0, 1, 2), P)
    for off in (-0.3 * P, 0.3 * P):
        heard.hear(ticks, [(t + off, x) for t, x in _ticks(1, 2)], P)
    assert [t for t, _ in ticks] == [t for t, _ in _ticks(0, 1, 2)]


def test_the_history_is_the_last_that_many_seconds_and_the_tick_then_in_force():
    ticks: deque = deque()
    heard.hear(ticks, _ticks(*range(400)), P)
    oldest = ticks[-1][0] - HISTORY
    assert ticks[0][0] <= oldest < ticks[1][0]


def test_a_tick_is_in_force_until_the_next():
    ticks = deque(_ticks(0, 1, 2, 3))
    assert [_roll(ticks, n) for n in (1.0, 1.5, 1.99)] == pytest.approx([1.0] * 3)
    assert _roll(ticks, 2.0) == pytest.approx(2.0)


def test_one_tick_missing_is_the_last_ones_setpoint_still():
    assert _roll(deque(_ticks(0, 1, 3)), 2.5) == pytest.approx(1.0)


def test_in_a_hole_the_plate_went_straight():
    """The telemetry's ticks alone: 16 apart."""
    ticks = deque(_ticks(0, 16, 32))
    assert [_roll(ticks, n) for n in (4.0, 16.0, 29.0)] == pytest.approx([4.0, 16.0, 29.0])


@pytest.mark.parametrize("n", [1.0, 2.0, 20.0, 39.0])
def test_in_a_long_hole_the_setpoint_is_not_known(n):
    ticks = deque(_ticks(0, 40, 41))  # 50 ms
    assert _roll(ticks, n) is None
    assert (
        _roll(ticks, 0.0) is None
    )  # (nor is it at its first end, where only what follows tells how long that tick was in force)
    assert _roll(ticks, 40.5) == pytest.approx(40.0)


def test_before_the_first_tick_and_past_the_last_the_setpoint_is_not_known():
    ticks = deque(_ticks(5, 6, 7))
    assert _roll(ticks, 4.9) is None and _roll(deque(), 5.0) is None
    assert _roll(ticks, 9.0) == pytest.approx(
        7.0
    )  # (the last may be the only one of its batch: its successor is not heard of yet)
    assert _roll(ticks, 9.1) is None
