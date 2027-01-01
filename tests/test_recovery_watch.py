"""Loss of recovery proof while a Go runs stops it and invalidates the proof."""

from types import SimpleNamespace

import pytest

from host.rtclient.turnsproof import TurnsProof
from host.served import realmove, realwatch
from host.session.basicmodes import Hold
from tests.livestub import host_stub, live_stub, resting_machine, session_stub


def _lost() -> str:
    return "camera coverage lost"


def _broken() -> str:
    raise RuntimeError("no camera")


@pytest.mark.parametrize(
    ("guard", "why"), [(_lost, "camera coverage lost"), (_broken, "recovery guard failed: RuntimeError: no camera")]
)
def test_watchdog_holds_recovery_when_camera_coverage_is_lost(guard, why):
    machine = resting_machine(turns_proof=TurnsProof())
    machine.turns_proof.proven, machine.turns_proof.epoch = True, 2
    go = realmove.Go(SimpleNamespace(T=10.0), t0=0.0)
    go.recovery_epoch = 2
    go.recovery_check = guard
    host = host_stub(mode=go, power="on", t=1.0)
    session = session_stub(host=host, machine=machine)
    live = live_stub(session=session)
    live.started_by = 1
    live.lease.holder = 1

    realwatch.watch(live)

    assert not machine.turns_proof.proven
    assert machine.turns_proof.epoch == 3
    assert go.dropped == why
    assert isinstance(host.mode, Hold)
