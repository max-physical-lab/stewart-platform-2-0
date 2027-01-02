"""host/session/heard.py: the setpoints heard of, put in the order of their times, and the one in force at a time. Where no tick tells it, it is worked out,
and `at` says how far the nearest tick is: a pose of another time never passes for one of this."""

from collections import deque

import re
from pathlib import Path

import numpy as np
import pytest

from hwc.serve.machine.heard import HISTORY
from hwc.serve.machine import heard

P = 1 / 800  # s between two ticks


def _pose(t: float) -> np.ndarray:
    return np.array([0.0, 0.0, 30.0, 40.0 * t, -10.0 * t, 0.0])


def _ticks(*ns: int) -> list[tuple[float, np.ndarray]]:
    return [(1.0 + n * P, _pose(n * P)) for n in ns]


def _at(ticks: deque, n: float, asked: deque | None = None) -> tuple[float, float]:
    """(the setpoint at tick n, by the tick whose setpoint it is; ticks from n to the nearest one known)."""
    got = heard.at(ticks, deque() if asked is None else asked, 1.0 + n * P, P)
    assert got is not None
    return round(float(got[0][3]) / 40.0 / P, 6), round(got[1] / P, 6)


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
    assert [_at(ticks, n) for n in (1.0, 1.5, 1.99, 2.0)] == [(1, 0), (1, 0), (1, 0), (2, 0)]


def test_one_tick_missing_is_the_last_ones_setpoint_still():
    assert _at(deque(_ticks(0, 1, 3)), 2.5) == (1, 0)


@pytest.mark.parametrize("hole", [16, 40, 90])
def test_in_a_hole_the_plate_went_straight_and_the_nearest_end_is_said(hole):
    """16 ticks: the telemetry's alone."""
    ticks = deque(_ticks(0, hole, hole + 1))
    assert [_at(ticks, n) for n in (0, 4, hole / 2, hole - 3, hole)] == [
        (0, 0), (4, -4), (hole / 2, -hole / 2), (hole - 3, 3), (hole, 0)
    ]  # fmt: skip


def test_past_the_last_tick_and_the_next_with_nothing_asked_the_setpoint_stands_and_its_age_is_said():
    ticks = deque(_ticks(5, 6, 7))
    assert _at(ticks, 9) == (7, 0)  # (the last may be the only one of its batch: its successor is not heard of yet)
    assert _at(ticks, 20) == (7, -13)


def _way(asks: list[tuple[int, float]], x: float, ticks: int) -> list[float]:
    """Where the daemon's filter is at each tick, from rest at x: x'' = w^2 (asked - x) - 2 w x', in steps of 10 us."""
    w, v, h, way = heard.STREAM_OMEGA, 0.0, P / 125, []
    for n in range(ticks):
        way.append(x)
        u = [u for ti, u in asks if ti <= n][-1]
        for _ in range(125):
            v += (w * w * (u - x) - 2 * w * v) * h
            x += v * h
    return way


def _asked(asks: list[tuple[int, float]]) -> deque:
    asked: deque = deque()
    for n, u in asks:
        heard.ask(asked, 1.0 + n * P, np.full(6, u))
    return asked


@pytest.mark.parametrize("off", [0.0, 2.0], ids=["it was where it was asked to be", "it was 2 deg off"])
def test_past_the_last_tick_the_setpoint_goes_after_what_is_asked_as_the_daemons_filter_does(off):
    asks = [(-20, 1.0), (3, 3.0), (10, 2.0), (17, -1.0), (24, -1.5)]  # (tick, deg)
    ticks, asked = deque([(1.0, np.full(6, 1.0 + off))]), _asked(asks)
    for n, x in enumerate(_way(asks, 1.0 + off, 80)):
        if n > 2:
            got = heard.at(ticks, asked, 1.0 + n * P, P)
            assert got is not None and got[1] == pytest.approx(-n * P) and np.abs(got[0] - x).max() < 0.005, n


@pytest.mark.parametrize("off", [0.0, 0.8], ids=["it went as asked", "it came out 0.8 deg off"])
def test_in_a_hole_the_setpoint_goes_after_what_was_asked_and_meets_the_tick_at_its_end(off):
    """Asked out by 2 deg and back within the hole: on the line between its ends it would have stood."""
    asks, end = [(-20, 1.0), (3, 3.0), (25, 1.0)], 70
    way = _way(asks, 1.0, end + 1)
    ticks = deque([(1.0, np.full(6, way[0])), (1.0 + end * P, np.full(6, way[end] + off))])
    assert max(way) > 2.5 and abs(way[end] - way[0]) < 0.01
    for n in range(1, end):
        got = heard.at(ticks, _asked(asks), 1.0 + n * P, P)
        assert got is not None and got[1] == pytest.approx(min(-n * P, (end - n) * P, key=abs), abs=1e-9)
        assert np.abs(got[0] - (way[n] + off * n / end)).max() < 0.005, n


def test_the_filter_is_the_daemons():
    source = Path(__file__).parents[1] / "rtcore/crates/sp2-core/src/engine/pose_filter.rs"
    omega = re.search(r"^const STREAM_OMEGA: f64 = ([0-9.]+);", source.read_text(), re.M)
    assert omega is not None and float(omega[1]) == heard.STREAM_OMEGA


def test_of_what_was_asked_no_more_is_kept_than_is_of_use_however_long_no_tick_comes():
    ticks, asked = deque(_ticks(0)), deque()
    for n in range(0, 8000, 7):
        heard.ask(asked, 1.0 + n * P, _pose(n * P))
    assert asked[0][0] <= asked[-1][0] - 2 * HISTORY < asked[1][0]
    behind = 7994 - _at(ticks, 7994, asked)[0]
    assert behind == pytest.approx(2 / heard.STREAM_OMEGA / P + 3.5, abs=3.5)  # (asked every 7th tick)


def test_before_the_first_tick_nothing_is_known():
    asked = deque(_ticks(1, 2))
    assert heard.at(deque(_ticks(5, 6, 7)), asked, 1.0 + 4 * P, P) is None
    assert heard.at(deque(), asked, 1.0 + 4 * P, P) is None
