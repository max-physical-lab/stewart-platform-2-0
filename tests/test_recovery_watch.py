"""Loss of recovery proof while a Go runs stops it and invalidates the proof."""

from types import SimpleNamespace

from host.served import realhold, realmove
from host.session.basicmodes import Hold
from tests.livestub import host_stub, live_stub, resting_machine, session_stub


def test_watchdog_holds_recovery_when_camera_coverage_is_lost():
    machine = resting_machine(admits_turns_proven=True, turns_proven=True, turns_epoch=2)

    def end_proof():
        machine.turns_proven = False
        machine.turns_epoch += 1

    machine.end_turns_proven = end_proof
    machine.prove_turns = lambda proven, epoch: None
    go = realmove.Go(SimpleNamespace(T=10.0), t0=0.0)
    go.recovery_epoch = 2
    go.recovery_check = lambda: "camera coverage lost"
    host = host_stub(mode=go, power="on", t=1.0)
    session = session_stub(host=host, machine=machine)
    live = live_stub(session=session)
    live.started_by = 1
    live.lease.holder = 1

    realhold.watch(live)

    assert not machine.turns_proven
    assert machine.turns_epoch == 3
    assert go.dropped == "camera coverage lost"
    assert isinstance(host.mode, Hold)
