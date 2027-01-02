"""A move home on the camera's whole-turn proof (hwc/serve/machine/orders.py `install`, host/served/orders.py `_renew`): the daemon is given its path marked as a recovery, and its
start and each renewal only while the camera's evidence permits it and the turns-proven state the move was admitted under still holds (#1362). What
ends either ends the move, and the proof with it."""

from __future__ import annotations

import math
import threading
import time
from collections.abc import Callable
from typing import Any

import pytest

from hwc.serve.refused import Refused
from host.rules import zeros
from host.served.realmove import Go
from host.served.rtrun import RtRunner
from hwc.serve.machine.modes import Hold
from tests.livestub import host_stub, rt_runner_stub, started
from tests.machinestub import DaemonStub
from tests.test_real_stop_epoch import plan_stub

PROOF, EVIDENCE = "the camera's whole-turn proof ended", "the camera lost a sticker"
LEASE_S = 0.2


class Home:
    """A move home admitted under the proof, and the runner that is to start it. `evidence`: why the camera's evidence no longer permits it; `reads`:
    how often its lease was read; `at_read(n, do)`: `do` runs within that read, after its check and before its write."""

    def __init__(self, on: Callable[[str], Any] = lambda cmd: None) -> None:
        self.runner: RtRunner = rt_runner_stub(host=host_stub(power="on"))
        self.machine: Any = self.runner.machine
        self.machine.client = self.daemon = DaemonStub(on)
        self.machine.turns_proof.proven = True
        self.evidence: str | None = None
        self.reads, self.does = 0, dict[int, Callable[[], None]]()
        self.go = Go(plan_stub())
        self.go.recovery_epoch, self.go.recovery_check = self.machine.turns_proof.epoch, lambda: self.evidence
        self.go.recovery_deadline = self._until

    def _until(self) -> float:
        self.reads += 1
        self.does.get(self.reads, lambda: None)()
        return time.monotonic() + LEASE_S + 0.001 * self.reads  # (each read permits it for longer: a renewal is due)

    def leases(self) -> list[str]:
        return [cmd for cmd in self.daemon.sent if cmd.endswith("_recovery")]


def end(home: Home) -> None:
    zeros.end_turns_proven(home.machine)


def end_and_prove_again(home: Home) -> None:
    zeros.end_turns_proven(home.machine)
    zeros.prove_turns_unless_ended(home.machine, True, zeros.turns_epoch(home.machine))


def test_a_move_home_plays_on_a_lease_that_is_renewed_while_the_evidence_holds():
    home = Home()
    started(home.runner, home.go)
    home.runner.orders.step()
    (path,) = home.daemon.of("load_trajectory")
    (start,), (renewal,) = home.daemon.of("start_recovery"), home.daemon.of("renew_recovery")
    assert path["recovery"] is True and start["traj_id"] == renewal["traj_id"] == path["traj_id"]
    assert 0 < start["expires_at"] - time.monotonic() <= 2 * LEASE_S and renewal["expires_at"] > start["expires_at"]
    assert home.runner.host.mode is home.go and "start_trajectory" not in home.daemon.sent


@pytest.mark.parametrize("ends", [end, end_and_prove_again])
def test_an_end_of_the_proof_between_the_starts_check_and_its_write_sends_no_start(ends: Callable[[Home], None]):
    """Proven again meanwhile, it is another proof than the one the move was admitted under."""
    home = Home()
    home.does[1] = lambda: ends(home)
    with pytest.raises(Refused, match=PROOF):
        started(home.runner, home.go)
    assert home.leases() == [] and isinstance(home.runner.host.mode, Hold)


def test_evidence_lost_while_the_path_is_loaded_sends_no_start():
    home = Home(on=lambda cmd: setattr(home, "evidence", EVIDENCE))
    with pytest.raises(Refused, match=EVIDENCE):
        started(home.runner, home.go)
    assert home.daemon.sent == ["load_trajectory"] and isinstance(home.runner.host.mode, Hold)


@pytest.mark.parametrize("until", [None, math.nan, 0.0])
def test_a_lease_with_no_end_to_come_sends_no_start(until: Any):
    home = Home()
    home.go.recovery_deadline = lambda: until
    with pytest.raises(Refused, match="expired"):
        started(home.runner, home.go)
    assert home.leases() == []


@pytest.mark.parametrize("what", ["the proof", "the evidence"])
def test_what_ends_before_a_renewal_is_written_ends_the_move_and_its_proof(what: str):
    home = Home()
    started(home.runner, home.go)
    if what == "the proof":
        home.does[2] = lambda: end(home)  # (after the renewal's check)
    else:
        home.evidence = EVIDENCE
    home.runner.orders.step()
    assert home.leases() == ["start_recovery"] and home.daemon.sent[-1] == "hold"
    assert home.go.dropped == f"recovery_ended: {PROOF if what == 'the proof' else EVIDENCE}"
    assert isinstance(home.runner.host.mode, Hold) and home.machine.turns_proof.proven is False


def test_an_end_waits_for_a_lease_write_in_progress():
    """The write is made under the proof's own lock, so no end lands between its check and the write (RtMachine.proven_send)."""
    waited: list[bool] = []

    def end_meanwhile(cmd: str) -> None:
        if cmd == "start_recovery":
            ender.start()
            ender.join(0.3)
            waited.append(ender.is_alive())

    home = Home(on=end_meanwhile)
    ender = threading.Thread(target=home.machine.turns_proof.end)
    started(home.runner, home.go)
    ender.join(5.0)
    assert waited == [True] and not ender.is_alive() and home.machine.turns_proof.proven is False
