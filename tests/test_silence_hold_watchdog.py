"""SC3 (#1199), the watchdog's side (host/served/realhold.py `broken`): the G474's host-silence hold abandons the run that was under way when it
began; a run asked for during the hold is the explicit request that ended it (its start's MOTION: host/served/orders.py `ready`), so the watchdog leaves
it, whatever the last HEALTH still says. 11-18: the watchdog abandoned that new Move before its MOTION was sent, so the hold never ended (the daemon's
re-cover is #1561, jobs 32802 and 32773). The daemon's RtMachine.motion_hold path: tests/test_rtclient_e2e.py."""

from __future__ import annotations

import pytest

from host.served.realhold import broken
from tests.livestub import resting_machine, session_stub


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


def test_no_run_is_nothing_to_abandon():
    assert broken(_session(1), None, False, by=None, since=None) is None
