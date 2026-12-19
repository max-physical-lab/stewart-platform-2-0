"""SC3 (#1199), the watchdog's side (host/served/realhold.py `broken`): the G474's host-silence hold abandons the run that was under way when it
began, and a run whose MOTION was refused; a run asked for during the hold is the explicit request that ends it, so the watchdog leaves it to
the runner's MOTION (rtcore/crates/sp2-daemon/src/rt_loop.rs, host/served/rtrun.py). 11-18: the watchdog abandoned that new Move before its first tick sent the MOTION,
so the hold never ended (the Python injector's test, deleted with the Python runner; the daemon's re-cover is #1561, jobs 32802 and 32773). The daemon's RtMachine.motion_hold path: tests/test_rtclient_e2e.py."""

from __future__ import annotations

import pytest

from host.served.realhold import broken
from host.session.basicmodes import Hold
from tests.livestub import resting_machine, session_stub

GO = object()  # a run's mode (any non-Hold): a Go, a script, a Balance


def _session(hold: int | None):
    return session_stub(machine=resting_machine(motion_hold=lambda: hold))


@pytest.mark.parametrize(
    "since, hold, mode, abandoned",
    [
        (None, 1, GO, True),  # installed before the hold began: abandoned, it never resumes
        (1, 2, GO, True),  # installed during an earlier hold, a new one since: abandoned
        (1, 1, GO, False),  # asked for during this hold: the runner's MOTION ends it
        (1, 1, Hold(), True),  # asked for during it, its MOTION refused (the runner put the host in Hold): over
        (None, None, GO, False),  # no hold
    ],
)
def test_the_hold_abandons_a_run_from_before_it_and_leaves_one_asked_for_during_it(since, hold, mode, abandoned):
    why = broken(_session(hold), None, False, by=1, since=since, mode=mode)
    assert (why is not None) == abandoned, why
    if why is not None:
        assert f"hold {hold}" in why and "abandoned" in why


def test_no_run_is_nothing_to_abandon():
    assert broken(_session(1), None, False, by=None, since=None, mode=GO) is None
