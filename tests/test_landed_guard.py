"""tests/realws.py `landed` (#570): a hang guard on a Move home, not a deadline: it passes a slow plate that keeps coming closer, and fails one that stands."""

from types import SimpleNamespace

import asyncio

import pytest

from host.served import realscripts
from tests import realws
from tests.livestub import live_stub


def _live():
    return live_stub(session=SimpleNamespace(status=lambda: SimpleNamespace(state="on")), started_by=None)


def _plate(monkeypatch, offsets):
    """The plate's distance from home at each look (deg), the last one repeated."""
    it = iter(offsets)
    cur = [next(it)]

    def home_offset(_s):
        cur[0] = next(it, cur[0])
        return cur[0]

    monkeypatch.setattr(realscripts, "home_offset", home_offset)
    monkeypatch.setattr(realscripts, "at_home", lambda _s: None if cur[0] <= 0.5 else f"{cur[0]:.2f} deg off")


def test_a_slow_plate_that_keeps_coming_closer_lands_past_the_stall_time(monkeypatch):
    monkeypatch.setattr(
        realws, "STALL_S", 0.5
    )  # (looks come every 0.1 s: ten of them do not move it, the plate moves at every one)
    _plate(monkeypatch, [12.0 - 0.2 * k for k in range(60)])
    asyncio.run(realws.landed(_live(), timeout=60.0))


def test_a_plate_that_stands_is_called_stuck_after_the_stall_time(monkeypatch):
    monkeypatch.setattr(realws, "STALL_S", 0.5)
    _plate(monkeypatch, [12.0])
    with pytest.raises(AssertionError, match="stopped coming closer"):
        asyncio.run(realws.landed(_live(), timeout=60.0))


def test_home_fault_reports_the_cause_before_waiting_for_a_stall(monkeypatch):
    _plate(monkeypatch, [12.0])
    live = _live()
    live.session.status = lambda: SimpleNamespace(state="fault", fault="link lost")
    with pytest.raises(AssertionError, match="Move home fault: link lost"):
        asyncio.run(realws.landed(live, timeout=0.0))
