"""The host's maps between its clock and the G474's after either restarts (host/clocksync.py, host/host.py Reading)."""

from types import SimpleNamespace

import numpy as np
import pytest

from host.clocksync import ClockSync
from host.host import AGE_MAX, Reading
from host.fwplay import RISE


def _st(now, off=float("nan")):
    return SimpleNamespace(now=now, off=off)


def test_a_g474_that_restarts_moves_the_uplink_offset_but_a_latency_spike_does_not():
    s = ClockSync()
    s.status(10.0, _st(80.0))  # the G474 is 70 s ahead: arrival - now = -70
    assert s.up == pytest.approx(-70.0)
    s.status(10.05, _st(80.0 - 0.5 + 0.05))  # half a second late: latency, the minimum stays (up to its leak)
    assert s.up == pytest.approx(-70.0, abs=1e-3)
    s.status(100.0, _st(2.0))  # restarted: its clock from 0 again, 90 s on
    assert s.up == pytest.approx(98.0)
    s.status(100.1, _st(2.1))
    assert s.up == pytest.approx(98.0, abs=RISE * 0.2 + 1e-9)
    assert s.local(100.1) == pytest.approx(2.1)  # theta = -up while the G474 has no offset of its own


def test_a_read_is_carried_at_its_rate_only_a_little_way_and_never_back():
    r = Reading(np.array([5.0, 5.0]), np.array([1.0, 1.0]), np.array([2.0, 2.0]))
    assert r.at(5.01)[0] == pytest.approx(1.02)
    assert r.at(60.0)[0] == pytest.approx(1.0 + 2.0 * AGE_MAX)  # a clock map off by 55 s: not 110 rad away
    assert r.at(-30.0)[0] == pytest.approx(1.0)  # a map ahead of the read: the read as it is
