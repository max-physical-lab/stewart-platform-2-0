"""#1525, the watchdog's side (host/served/realhold.py `daemon_dropped`): a trajectory the daemon abandoned (rtcore `invalidate_motion`,
told to the host as the `motion_abandoned` event, RtMachine.handle_event) ends the move in hand `dropped` with the daemon's reason
(host/served/realmove.py `ended`), not run out and read `short`. Only a Trajectory abandon ends a run (a run is a trajectory in the daemon);
each abandon is read once. Through the real daemon: tests/test_rtclient_e2e.py."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

import pytest

from host.served import realhold, realmove
from host.served.realhold import daemon_dropped
from host.session.basicmodes import Hold
from tests.livestub import LeaseStub, host_stub, live_stub, resting_machine, runner_stub, session_stub

REASON = "the link clock could not be read"


def _machine(kind: str | None):
    """The rtcore machine (RtMachine's own event path), told one abandon of a motion of `kind`; None: told nothing."""
    machine = resting_machine()
    if kind is not None:
        machine.handle_event({"event": "motion_abandoned", "reason": REASON, "mode": kind})
    return machine


def _go() -> realmove.Go:
    return realmove.Go(cast(Any, SimpleNamespace(T=1.0)), t0=0.0)


def test_a_dropped_trajectory_ends_the_move_dropped_with_the_daemons_reason():
    go = _go()
    assert daemon_dropped(_machine("Trajectory"), go) == f"the daemon dropped the motion: {REASON}"
    s = session_stub(runner=runner_stub(clock=SimpleNamespace(now=lambda: 2.5)))
    assert realmove.ended(s, go) == {"outcome": "dropped", "why": REASON, "t": 2.5}


@pytest.mark.parametrize(
    "kind, mode",
    [
        ("PoseStream", "go"),  # a stream's abandon: the next target re-arms it, no run ends
        ("Trajectory", Hold()),  # no run in hand: nothing to end
        (None, "go"),  # nothing abandoned
    ],
)
def test_no_run_ends_for_an_abandon_that_is_not_its_trajectory(kind, mode):
    machine = _machine(kind)
    m = _go() if mode == "go" else mode
    assert daemon_dropped(machine, m) is None
    assert machine.take_abandon() is None, "the abandon was not taken: a later run would read it as its own"
    if isinstance(m, realmove.Go):
        assert m.dropped is None


def test_one_abandon_is_read_once():
    machine, go = _machine("Trajectory"), _go()
    assert daemon_dropped(machine, go) is not None
    assert daemon_dropped(machine, _go()) is None, "one abandon dropped a second run"


def test_the_watchdog_ends_a_move_the_daemon_dropped_once_with_its_reason():
    """The pass itself (realhold.watch): a Go under way, not over, that the daemon dropped is held at once with the daemon's reason, and
    the Go reads `dropped`; the next pass, with nothing new abandoned, holds nothing."""
    go = realmove.Go(cast(Any, SimpleNamespace(T=0.5)), t0=0.0)
    s = session_stub(
        host=host_stub(power="on", mode=go, t=0.1, lost=None), runner=runner_stub(), machine=_machine("Trajectory")
    )
    held: list = []
    live = live_stub(
        session=s,
        started_by=None,
        lease=LeaseStub(holder=None),
        current_trial=None,
        _finishing=None,
        _out=lambda m: held.append(("out", m)),
        hold=lambda why=None, label="idle", stopped=False: held.append(why),
    )
    realhold.watch(live)
    realhold.watch(live)
    assert held == [f"the daemon dropped the motion: {REASON}"] and go.dropped == REASON
