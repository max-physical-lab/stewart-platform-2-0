"""The turns-proven state a machine may carry, and the power-loss read: pure facts about the zeros state, owned by the
cal layer (host/rules/zeros.py reads them from here, host/safety/lastpose.py too)."""

from typing import Protocol, runtime_checkable


def power_lost(prev: tuple[str, int], cur: tuple[str, int]) -> bool:
    """Observed power loss between two reads of (state, qok): the motor supply dropped or the board reset (a state that was not off is now off),
    or a leg's read dropped (a drive reset or a re-adopt). No command is needed for it."""
    (ps, pq), (cs, cq) = prev, cur
    return (ps != "off" and cs == "off") or (pq & ~cq) != 0


@runtime_checkable
class TurnsProvenHolder(Protocol):
    """The machine that carries the turns-proven state: the rtcore machine (host/rtclient/machine.py). Only one that admits Enable under the
    state takes it (admits_turns_proven); the Python machine and the emulator carry neither field, so they never take it."""

    admits_turns_proven: bool
    # in memory only (a hub restart clears it); ended by the keeper's events and the rtcore machine's commands
    turns_proven: bool
    # counts every end of the state: a proof taken across an end is void (prove_turns_unless_ended)
    turns_epoch: int

    def end_turns_proven(self) -> None:
        """Ends the state and counts the end. The machine does it itself, so the rtcore client does not import this module."""

    def prove_turns(self, proven: bool, epoch: int) -> None:
        """Sets the state unless an end counted since `epoch` (the count a check read before its still). The count and the set happen under one
        lock on the machine, so no end lands between them."""


def end_turns_proven(m: object) -> None:
    """Ends the state on a machine that carries it: the machine counts the end (its own end_turns_proven)."""
    if isinstance(m, TurnsProvenHolder):
        m.end_turns_proven()
