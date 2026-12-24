"""A move home's lease writes (start and renewal, host/served/rtrun.py) reach the daemon only while the turns-proven state the move was admitted
under still holds. An end that lands after the check and before the write is not sent, and the move ends in an idle Hold (#1362).
Mutant: the write made without re-reading the proof under the turns lock (RtMachine.proven_send), or the check moved back before the write."""

from __future__ import annotations

import threading
import time
from typing import Any, cast

import numpy as np

from host.rules import zeros
from host.served.realmove import Go
from host.served.rtrun import RtRunner
from host.session.host import Hold
from tests.livestub import host_stub
from tests.machinestub import MachineStub
from tests.manualclock import ManualClock

LOST = "the camera's whole-turn proof ended"


class _Plan:
    T = 0.5

    def __call__(self, t: float) -> np.ndarray:
        return np.zeros(6)


class _Ticket:
    def wait(self) -> str:
        return "ok"


class _Client:
    """The daemon's IPC client as RtRunner uses it: every lease write it is sent, in order."""

    connected = True

    def __init__(self) -> None:
        self.sent: list[str] = []

    def load_trajectory(
        self, traj_id: int, dt: float, poses: Any, timeout_s: float = 5.0, *, recovery: bool = False
    ) -> str:
        return "ok"

    def rpc(self, cmd: str, params: Any = None, timeout_s: float = 2.0) -> str:
        self.sent.append(cmd)
        return "ok"

    def begin_rpc(self, cmd: str, params: Any = None, timeout_s: float = 2.0) -> _Ticket:
        self.sent.append(cmd)
        return _Ticket()

    def send_pose_target(self, pose: Any, ttl_s: float) -> None:
        return None


class _Machine(MachineStub):
    """The rtcore machine in the turns-proven state: the zeros doubted, the whole turns proven at rest."""

    def __init__(self) -> None:
        super().__init__()
        self.client = _Client()
        self.zeros_unverified = "doubt (test)"
        self.turns_proven = True

    def resume_motion(self, cone: object = None) -> None:
        return None


def _holds(machine: _Machine, epoch: int) -> bool:
    return zeros.trust_of(cast(Any, machine)) is zeros.ZeroTrust.WHOLE_TURNS and zeros.turns_epoch(machine) == epoch


def _home(machine: _Machine, ends_at: int | None, reprove: bool = False) -> Go:
    """A move home admitted under the proof. Its expiry reads (the lease the daemon is told) are numbered; the state ends on read `ends_at`,
    after that read's proof check and before its write: the end that lands in the gap."""
    mode = Go(_Plan())
    epoch = machine.turns_epoch
    mode.recovery_epoch = epoch
    mode.recovery_check = lambda: None if _holds(machine, epoch) else LOST
    reads = [0]

    def deadline() -> float:
        reads[0] += 1
        if reads[0] == ends_at:
            zeros.end_turns_proven(machine)
            if reprove:
                zeros.prove_turns_unless_ended(machine, True, zeros.turns_epoch(machine))
        return time.monotonic() + 0.2 + 0.001 * reads[0]

    mode.recovery_deadline = deadline
    return mode


def _runner(machine: _Machine, mode: Go) -> RtRunner:
    host = host_stub(power="on", mode=mode, measured=lambda: [0.0] * 6)
    return RtRunner(host, cast(Any, machine), ManualClock(), rate=200.0)


def test_an_end_between_the_start_check_and_its_write_sends_no_start():
    """The start's check is the third read: the end lands after it (zeros.end_turns_proven), so no start_recovery is written and the move is
    abandoned to an idle Hold."""
    machine = _Machine()
    mode = _home(machine, ends_at=3)
    runner = _runner(machine, mode)
    runner.forward_mode()
    assert machine.turns_proven is False
    assert "start_recovery" not in machine.client.sent, machine.client.sent
    assert isinstance(runner.host.mode, Hold) and runner.host.mode.label == "idle", runner.host.mode


def test_a_proof_taken_again_after_an_end_does_not_admit_a_write_made_under_the_earlier_one():
    """The state is proven again (a new epoch) between the start's check and its write: the move was admitted under the earlier epoch, so no
    start_recovery is written (RtMachine.proven_send compares the epoch, not only the flag)."""
    machine = _Machine()
    mode = _home(machine, ends_at=3, reprove=True)
    runner = _runner(machine, mode)
    runner.forward_mode()
    assert "start_recovery" not in machine.client.sent, machine.client.sent
    assert isinstance(runner.host.mode, Hold) and runner.host.mode.label == "idle", runner.host.mode


def test_an_end_between_a_renewal_check_and_its_write_sends_no_renewal():
    """A started move whose state ends on the renewal's check: the renewal is not written, and the move is abandoned to an idle Hold."""
    machine = _Machine()
    # reads 1-4 are the start's checks (the last after its write); read 5 is the renewal's
    mode = _home(machine, ends_at=5)
    runner = _runner(machine, mode)
    runner.forward_mode()
    assert machine.client.sent == ["start_recovery"], machine.client.sent
    assert runner.host.mode is mode
    runner.forward_mode()
    assert machine.turns_proven is False
    assert "renew_recovery" not in machine.client.sent, machine.client.sent
    assert isinstance(runner.host.mode, Hold) and runner.host.mode.label == "idle", runner.host.mode


class _EndingDuringWrite(_Client):
    """A daemon client whose first lease write runs while another thread ends the state: the ender is started inside the write."""

    def __init__(self, machine: _Machine) -> None:
        super().__init__()
        self.machine = machine
        self.ender: threading.Thread | None = None
        self.blocked_during_write: bool | None = None

    def begin_rpc(self, cmd: str, params: Any = None, timeout_s: float = 2.0) -> _Ticket:
        self.sent.append(cmd)
        if self.ender is None:
            self.ender = threading.Thread(target=self.machine.end_turns_proven)
            self.ender.start()
            self.ender.join(0.3)
            self.blocked_during_write = self.ender.is_alive()
        return _Ticket()


def test_an_end_waits_for_a_lease_write_in_progress():
    """The write is made under turns_lock: an end from another thread does not complete while the write is in progress, so no end lands
    between the proof check and the write (RtMachine.proven_send). Mutant: the write made after the lock is released, which lets the end
    complete during it."""
    machine = _Machine()
    client = _EndingDuringWrite(machine)
    machine.client = client
    runner = _runner(machine, _home(machine, ends_at=None))
    runner.forward_mode()
    assert client.ender is not None
    assert client.blocked_during_write is True, "the end completed while the lease write was in progress"
    client.ender.join(5.0)
    assert not client.ender.is_alive()
    assert machine.turns_proven is False
