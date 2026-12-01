"""The host's maps between its clock and the G474's after either restarts (host/link/clocksync.py, host/session/host.py Reading)."""

from types import SimpleNamespace

import numpy as np
import pytest

from host.link.clocksync import RISE, ClockSync
from host.session.host import AGE_MAX, Reading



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



def test_an_offset_of_another_host_clock_is_not_this_links():
    """A G474 found on keeps the last host's offset (the emulator's stand-in tags from -1000 s) until this host's frames come, and none go
    while it is stopped: a round trip (off + up) past REBASE is not a latency, so theta is the uplink's alone, not 500 s off."""
    s = ClockSync()
    s.status(7.50, _st(7.46, off=1002.04))  # up 0.04: the G474 and the host on one clock; off: the stand-in's epoch
    assert s.theta == pytest.approx(-0.04) and s.local(7.5) == pytest.approx(7.46)
    s.status(7.75, _st(7.71, off=0.045))  # this host's frames in: its own least down latency, NTP's midpoint again
    assert s.theta == pytest.approx((0.045 - 0.04) / 2, abs=1e-3)


def test_an_offset_of_an_earlier_host_clock_is_not_this_links_either():
    """A hub restarted while the machine is off: the G474 keeps the previous hub's offset, whose link time began 5241 s before this one's
    (its tags larger: off + up = −5241 s, felix 11-30). The guard was one-sided: θ came out the midpoint, 2620 s off, and no camera frame
    found an encoder read near it. theta is the uplink's alone."""
    s = ClockSync()
    s.status(12.0, _st(20913.7, off=15660.7967))  # the G474 up 5.8 h; this hub's link time 12 s
    assert s.theta == pytest.approx(20901.7, abs=1e-6) and s.local(12.0) == pytest.approx(20913.7)

def test_a_read_is_carried_at_its_rate_only_a_little_way_and_never_back():
    r = Reading(np.array([5.0, 5.0]), np.array([1.0, 1.0]), np.array([2.0, 2.0]))
    assert r.at(5.01)[0] == pytest.approx(1.02)
    assert r.at(60.0)[0] == pytest.approx(1.0 + 2.0 * AGE_MAX)  # a clock map off by 55 s: not 110 rad away
    assert r.at(-30.0)[0] == pytest.approx(1.0)  # a map ahead of the read: the read as it is
