"""#1525, the watchdog's side (host/served/realwatch.py `daemon_dropped`): a trajectory the daemon abandoned (rtcore `invalidate_motion`,
told to the host as the `motion_abandoned` event, RtMachine.handle_event) ends the move it was loaded for `dropped` with the daemon's reason
(host/served/realmove.py `ended`), not run out and read `short`. The abandon names the trajectory's id; only the run the runner loaded under
that id ends (Orders.path_of), so an abandon read late ends no later run, and a stream's ends none. Each abandon is taken once. Through the
real daemon and RtRunner: tests/test_rtclient_e2e.py."""

from __future__ import annotations

from types import SimpleNamespace

import numpy as np
import pytest

from kin.crank import ZERO
from host.base.eventlog import EventLog
from host.base.linkvocab import Status
from host.rtclient.turnsproof import TurnsProof
from host.served import realmove, realwatch
from host.served.realwatch import daemon_dropped
from hwc.serve.machine.modes import Hold
from tests.livestub import (
    LeaseStub,
    host_stub,
    live_stub,
    resting_machine,
    rt_runner_stub,
    runner_stub,
    session_stub,
    started,
)
from tests.test_real_stop_epoch import plan_stub

REASON = "the link clock could not be read"
LOADED = 2  # the id the Go in hand was loaded under: the second one started


def _machine(kind: str | None, traj_id: int | None = LOADED):
    """The rtcore machine (RtMachine's own event path), told one abandon of a motion of `kind` (its trajectory id); None: told nothing."""
    machine = resting_machine(log=EventLog())
    if kind is not None:
        machine.handle_event({"event": "motion_abandoned", "reason": REASON, "mode": kind, "traj_id": traj_id})
    return machine


def _go() -> realmove.Go:
    return realmove.Go(plan_stub())


def _runner(go: realmove.Go):
    """A runner that plays `go`, after another one."""
    runner = rt_runner_stub(host=host_stub(power="on"))
    for one in (_go(), go):
        started(runner, one)
    return runner


def test_a_dropped_trajectory_ends_its_move_dropped_with_the_daemons_reason():
    go = _go()
    machine = _machine("Trajectory")
    machine.turns_proof = TurnsProof()
    machine.turns_proof.proven = True
    runner = _runner(go)
    go.recovery_epoch = 0  # (a recovery move: set on the installed one, whose install would ask for the camera's check)
    assert daemon_dropped(machine, runner, go) == f"the daemon dropped the motion: {REASON}"
    assert not machine.turns_proof.proven, "a dropped recovery move leaves its whole-turn proof standing"
    assert [(e["why"], e["mode"], e["traj_id"]) for e in machine.log.events("motion_abandoned")] == [
        (REASON, "Trajectory", LOADED)
    ]
    s = session_stub(runner=runner_stub(clock=SimpleNamespace(now=lambda: 2.5)))
    assert realmove.ended(s, go) == {"outcome": "dropped", "why": REASON, "t": 2.5}
    s.machine = resting_machine(status=lambda: Status(np.zeros(6), np.zeros(6), "fault", fault="leg 1 tripped"))
    assert realmove.ended(s, go)["why"] == f"{REASON}; the machine is in fault: leg 1 tripped"


@pytest.mark.parametrize(
    "kind, traj_id, mode",
    [
        ("PoseStream", None, "go"),  # a stream's abandon: the next target re-arms it, no run ends
        (
            "PoseStream",
            None,
            "unloaded",
        ),  # a stream's, while the run in hand has no trajectory id either: still not its
        ("Trajectory", LOADED - 1, "go"),  # an earlier trajectory's, read late: the Go in hand is not the one it ended
        ("Trajectory", LOADED, Hold(ZERO)),  # no run in hand: nothing to end
        (None, None, "go"),  # nothing abandoned
    ],
)
def test_no_run_ends_for_an_abandon_that_is_not_its_trajectory(kind, traj_id, mode):
    go = _go()
    machine = _machine(kind, traj_id)
    m = go if mode == "go" else _go() if mode == "unloaded" else mode
    assert daemon_dropped(machine, _runner(go), m) is None
    assert machine.take_abandon() is None, "the abandon was not taken: a later run would read it as its own"
    assert all(g.dropped is None for g in (go, m) if isinstance(g, realmove.Go))


def test_one_abandon_is_read_once():
    go = _go()
    machine, runner = _machine("Trajectory"), _runner(go)
    assert daemon_dropped(machine, runner, go) is not None
    assert daemon_dropped(machine, runner, go) is None, "one abandon was read twice"


@pytest.mark.parametrize("replaced", [False, True], ids=["nothing else comes", "another move takes its place"])
def test_the_watchdog_ends_a_move_the_daemon_dropped_once_with_its_reason(replaced):
    """The pass itself (realwatch.watch): a Go under way, not over, that the daemon dropped is held at once with the daemon's reason, and
    the Go reads `dropped`; the next pass, with nothing new abandoned, holds nothing. A move that came in its place before the hold runs on."""
    go, later = _go(), realmove.Go(plan_stub(), t0=0.0)
    runner, machine = _runner(go), _machine("Trajectory")
    host, runner.host.t = runner.host, 0.1

    def board():  # (read with the runner's lock let go, before the hold)
        if replaced:
            host.mode = later

    machine.motion_hold = board
    said: list = []
    live = live_stub(
        session=session_stub(host=host, runner=runner, machine=machine),
        started_by=1,
        lease=LeaseStub(holder=1),
        _out=said.append,
    )
    realwatch.watch(live)
    realwatch.watch(live)
    assert go.dropped == REASON
    if replaced:
        assert host.mode is later and said == []
    else:
        assert isinstance(host.mode, Hold)
        assert [m["message"] for m in said] == [f"holding: the daemon dropped the motion: {REASON}"]


def test_only_the_run_in_hand_has_a_path_and_its_id_is_the_one_the_daemon_was_given():
    first, later = _go(), _go()
    runner = _runner(first)
    assert runner.orders.path_of(first) == LOADED
    started(runner, later)
    assert [path["traj_id"] for path in runner.machine.client.of("load_trajectory")] == [1, 2, 3]
    assert (runner.orders.path_of(first), runner.orders.path_of(later)) == (None, 3)
    with runner.lock:
        runner.orders.hold()
    assert runner.orders.path_of(later) is None
