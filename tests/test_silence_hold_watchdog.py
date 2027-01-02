"""SC3 (#1199), the watchdog's side (host/served/realwatch.py `broken`): the G474's host-silence hold abandons the run that was under way when it
began; a run asked for during the hold is the explicit request that ended it (its start's MOTION: hwc/serve/machine/orders.py `ready`), so the watchdog leaves
it, whatever the last HEALTH still says. 11-18: the watchdog abandoned that new Move before its MOTION was sent, so the hold never ended (the daemon's
re-cover is #1561, jobs 32802 and 32773). The daemon's RtMachine.motion_hold path: tests/test_rtclient_e2e.py."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from host.served.realwatch import broken
from tests.livestub import resting_machine, session_stub
from tests.test_run_replaced import Served, _moving


def _session(hold: int | None):
    return session_stub(machine=resting_machine(motion_hold=lambda: hold))


@pytest.mark.parametrize(
    "since, hold, abandoned",
    [
        (None, 1, True),  # installed before the hold began: abandoned, it never resumes
        (1, 2, True),  # installed during an earlier hold, a new one since: abandoned
        (1, 1, False),  # asked for during this hold, which its start ended
        (None, None, False),  # no hold
    ],
)
def test_the_hold_abandons_a_run_from_before_it_and_leaves_one_asked_for_during_it(since, hold, abandoned):
    why = broken(_session(hold), None, False, by=1, since=since)
    assert (why is not None) == abandoned, why
    if why is not None:
        assert f"hold {hold}" in why and "abandoned" in why


def test_a_start_during_a_hold_remembers_it_so_the_watchdog_leaves_its_run(monkeypatch, tmp_path):
    served = Served(monkeypatch, tmp_path)
    live, s = served.live, served.live.session
    _moving(served)  # (what runs is looked at; a start from rest would want a fresh look of its own)
    s.machine.motion_hold = s.runner.machine.motion_hold = lambda: 1  # (the last HEALTH still says it)
    live.drive(1, SimpleNamespace(label="stream", outcome=None))
    assert broken(s, None, False, by=live.started_by, since=live.started_hold) is None


def test_no_run_is_nothing_to_abandon():
    assert broken(_session(1), None, False, by=None, since=None) is None
