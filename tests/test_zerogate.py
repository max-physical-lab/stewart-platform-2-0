"""host/cal/zerogate.py kick (#1671, #1690): the gate's automatic check ask is backed off, so repeated refusals while no still can verify the
zeros do not ORIGIN in a loop. Only an accepted ask starts the clock: a busy vision thread is re-asked at the next gate. While the whole turns are
proven but the fraction is pending (WHOLE_TURNS), the gate asks the check the same way, so a still near home completes the trust with no person."""

from types import SimpleNamespace

import pytest

from host.cal import zerogate
from tests.livestub import live_stub, resting_machine, session_stub


class Vision:
    def __init__(self, busy=False):
        self.asks: list[int] = []
        self.busy = busy

    def check_zeros(self, epoch):
        self.asks.append(epoch)
        if self.busy:
            raise ValueError("vision: busy (measuring): wait for it")


@pytest.fixture
def clock(monkeypatch):
    now = [1000.0]
    monkeypatch.setattr(zerogate, "time", SimpleNamespace(monotonic=lambda: now[0]))
    return now


def _live(vision, doubted: str | None = "legs [0] slipped"):
    return live_stub(
        session=session_stub(machine=resting_machine(zeros_unverified=doubted)),
        vision=vision,
        admitted_epoch=lambda: 7,
    )


def test_the_gate_asks_once_per_backoff(clock):
    v = Vision()
    gate_live = _live(v)
    zerogate.kick(gate_live)
    zerogate.kick(gate_live)
    assert v.asks == [7]  # (the refusal loop does not re-ask inside the backoff)
    clock[0] += zerogate.KICK_BACKOFF_S
    zerogate.kick(gate_live)
    assert v.asks == [7, 7]  # (after the backoff it asks again)


def test_a_busy_thread_is_reasked_at_the_next_gate(clock):
    v = Vision(busy=True)
    gate_live = _live(v)
    zerogate.kick(gate_live)
    zerogate.kick(gate_live)
    assert v.asks == [7, 7]  # (a refused ask starts no clock: the next gate asks again, inside the window)


def test_no_ask_when_the_zeros_are_not_doubted(clock):
    v = Vision()
    zerogate.kick(_live(v, doubted=None))
    assert v.asks == []


def test_the_gate_asks_the_check_while_the_fraction_is_pending(clock, monkeypatch):
    """#1690 review: WHOLE_TURNS (turns proven, fraction pending near home) asks the check from the gate only on a refusal: a refused drive asks
    once (backed off) and ends the proof. A permitted move home asks nothing — the check must never race the move it permits (it ends the proof
    before its still, and settling would stop the move partway)."""
    import numpy as np

    from host.base.linkvocab import Status
    from host.link.calmodel import Calib
    from host.rules import zeros
    from host.session.basicmodes import Hold
    from tests.livestub import host_stub
    from tests.rtstub import rt_machine

    m = rt_machine(Calib(legmap=(0, 1, 2, 3, 4, 5), sign=(1,) * 6, turns=(0,) * 6, zero=(0.0,) * 6))
    m.zeros_unverified = "zeros doubted (test)"
    m.zeros_injected = None
    m.turns_proven = True
    monkeypatch.setattr(
        m, "status", lambda: Status(np.zeros(6), np.zeros(6), state="off")
    )  # (at rest: a check asked now will run, so the proof ends for it)
    v = Vision()
    live = live_stub(
        session=session_stub(machine=m, host=host_stub(mode=Hold())),
        vision=v,
        admitted_epoch=lambda: 7,
    )
    why = zerogate.gate(live, "move")
    assert why and "whole turns are proven" in why and v.asks == [7] and not m.turns_proven
    assert zerogate.gate(live, "move") is not None and v.asks == [7]  # (the backoff holds: no second ask)
    zeros.prove_turns_unless_ended(m, True, zeros.turns_epoch(m))  # (a still proved the turns again)
    clock[0] += zerogate.KICK_BACKOFF_S
    assert (
        zerogate.gate(live, "move_home") is None and v.asks == [7] and m.turns_proven
    )  # (permitted: no ask, proof intact)


def test_a_refused_drive_while_a_recovery_move_runs_ends_no_proof_and_asks_nothing(clock, monkeypatch):
    """#1690 round 3 (wake-window race): a recovery move_home is installed and running under the whole-turns proof (the machine `on`, its mode
    bound to the proof epoch) when a second drive reaches the gate and is refused. Ending the proof here would void the running move's epoch
    and the watchdog would hold the machine mid-move. The gate refuses without ending the proof and asks no check: a check started now will
    not run (the machine is on, a move is installed), so the proof it would end is left untouched."""
    from types import SimpleNamespace as NS

    import numpy as np

    from host.base.linkvocab import Status
    from host.link.calmodel import Calib
    from host.rules import zeros
    from tests.livestub import host_stub
    from tests.rtstub import rt_machine

    m = rt_machine(Calib(legmap=(0, 1, 2, 3, 4, 5), sign=(1,) * 6, turns=(0,) * 6, zero=(0.0,) * 6))
    m.zeros_unverified = "zeros doubted (test)"
    m.zeros_injected = None
    m.turns_proven = True
    monkeypatch.setattr(
        m, "status", lambda: Status(np.zeros(6), np.zeros(6), state="on")
    )  # (the recovery move is running: the machine is on)
    epoch = zeros.turns_epoch(m)
    v = Vision()
    live = live_stub(
        session=session_stub(machine=m, host=host_stub(mode=NS(recovery_epoch=epoch))),
        vision=v,
        admitted_epoch=lambda: 7,
    )
    why = zerogate.gate(live, "move")
    assert why and "whole turns are proven" in why
    assert m.turns_proven and zeros.turns_epoch(m) == epoch  # (the running move's proof is intact)
    assert v.asks == []  # (no check is asked: none will run while the move runs)


def test_install_after_admission_finds_the_proof_it_was_admitted_under(clock):
    """#1690 review (install-after-kick): admission permits move home under WHOLE_TURNS, then install is asked under the runner lock. No ask at
    admission may end the proof between the two — the only path home must not livelock against its own check."""
    from host.link.calmodel import Calib
    from host.rules import zeros
    from tests.rtstub import rt_machine

    m = rt_machine(Calib(legmap=(0, 1, 2, 3, 4, 5), sign=(1,) * 6, turns=(0,) * 6, zero=(0.0,) * 6))
    m.zeros_unverified = "zeros doubted (test)"
    m.zeros_injected = None
    m.turns_proven = True
    epoch = zeros.turns_epoch(m)
    v = Vision()
    live = live_stub(session=session_stub(machine=m), vision=v, admitted_epoch=lambda: 7)
    assert zerogate.gate(live, "move_home") is None  # (admission)
    assert v.asks == [] and m.turns_proven and zeros.turns_epoch(m) == epoch
    assert zerogate.gate(live, "move_home", installing=True, rate_deg_s=0.0) is None  # (install, under the cap)
    assert v.asks == [] and m.turns_proven
