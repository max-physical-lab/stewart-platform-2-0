"""#1525, the watchdog's side (host/served/realhold.py `daemon_dropped`): a trajectory the daemon abandoned (rtcore `invalidate_motion`,
told to the host as the `motion_abandoned` event, RtMachine.handle_event) ends the move it was loaded for `dropped` with the daemon's reason
(host/served/realmove.py `ended`), not run out and read `short`. The abandon names the trajectory's id; only the run the runner loaded under
that id ends (RtRunner.traj_id_of), so an abandon read late ends no later run, and a stream's ends none. Each abandon is taken once. Through the
real daemon and RtRunner: tests/test_rtclient_e2e.py."""

from __future__ import annotations

import time
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.base.eventlog import EventLog
from host.base.linkvocab import Status
from host.served import realhold, realmove
from host.served.realhold import daemon_dropped
from host.served.rtrun import RtRunner
from host.session.basicmodes import Hold
from tests.livestub import LeaseStub, host_stub, live_stub, resting_machine, rt_runner_stub, runner_stub, session_stub
from tests.machinestub import MachineStub
from tests.manualclock import ManualClock

REASON = "the link clock could not be read"
LOADED = 7  # the id the runner loaded the Go in hand under


def _machine(kind: str | None, traj_id: int | None = LOADED):
    """The rtcore machine (RtMachine's own event path), told one abandon of a motion of `kind` (its trajectory id); None: told nothing."""
    machine = resting_machine(log=EventLog())
    if kind is not None:
        machine.handle_event({"event": "motion_abandoned", "reason": REASON, "mode": kind, "traj_id": traj_id})
    return machine


class _Plan:
    T = 1.0

    def __call__(self, t: float) -> np.ndarray:
        return np.zeros(6)


def _go() -> realmove.Go:
    return realmove.Go(_Plan(), t0=0.0)


def _runner(go: object):
    """The daemon runner's answer for the Go in hand: it loaded `go` under LOADED (RtRunner.traj_id_of), nothing else."""
    return rt_runner_stub(traj_id_of=lambda mode: LOADED if mode is go else None)


def test_a_dropped_trajectory_ends_its_move_dropped_with_the_daemons_reason():
    go = _go()
    machine = _machine("Trajectory")
    assert daemon_dropped(machine, _runner(go), go) == f"the daemon dropped the motion: {REASON}"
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
        ("Trajectory", LOADED, Hold()),  # no run in hand: nothing to end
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


def test_a_runner_that_names_no_trajectories_ends_nothing():
    """The frozen Python runner loads no trajectories in a daemon: no abandon of the daemon's can be its run's."""
    go = _go()
    assert daemon_dropped(_machine("Trajectory"), runner_stub(), go) is None and go.dropped is None


def test_the_watchdog_ends_a_move_the_daemon_dropped_once_with_its_reason():
    """The pass itself (realhold.watch): a Go under way, not over, that the daemon dropped is held at once with the daemon's reason, and
    the Go reads `dropped`; the next pass, with nothing new abandoned, holds nothing."""
    go = realmove.Go(cast(Any, SimpleNamespace(T=0.5)), t0=0.0)
    s = session_stub(
        host=host_stub(power="on", mode=go, t=0.1, lost=None), runner=_runner(go), machine=_machine("Trajectory")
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


class _Client:
    """The daemon's IPC client as RtRunner uses it, taking every trajectory and keeping the ids it was given."""

    connected = True

    def __init__(self) -> None:
        self.ids: list[int] = []

    def rpc(self, name: str, *args: Any, **kw: Any) -> str:
        return "ok"

    def load_trajectory(self, traj_id: int, dt: float, poses: Any, timeout_s: float = 5.0) -> str:
        self.ids.append(traj_id)
        return "ok"

    def send_pose_target(self, pose: Any, ttl_s: float) -> None:
        return None


class _LoadingMachine(MachineStub):
    def __init__(self) -> None:
        super().__init__()
        self.client = _Client()


def test_the_daemon_runner_names_the_go_in_hand_by_the_id_it_loaded_it_under():
    """RtRunner.traj_id_of, what daemon_dropped matches an abandon's id with: the Go it forwarded last, under the id the daemon was given;
    an earlier Go, once another took its place, has none."""
    machine = _LoadingMachine()
    first, later = _go(), _go()
    runner = RtRunner(host_stub(power="on", mode=first), cast(Any, machine), ManualClock(), rate=400.0)

    def forwarded(go: realmove.Go, n: int) -> None:
        with runner.lock:
            runner.host.mode = go
        deadline = time.monotonic() + 5.0
        while len(machine.client.ids) < n and time.monotonic() < deadline:
            time.sleep(0.005)
        assert len(machine.client.ids) == n, machine.client.ids

    runner.start()
    try:
        forwarded(first, 1)
        with runner.lock:
            assert runner.traj_id_of(first) == machine.client.ids[-1]
        forwarded(later, 2)
        with runner.lock:
            assert (runner.traj_id_of(later), runner.traj_id_of(first)) == (machine.client.ids[-1], None)
            assert machine.client.ids[0] != machine.client.ids[1]
    finally:
        runner.stop()
