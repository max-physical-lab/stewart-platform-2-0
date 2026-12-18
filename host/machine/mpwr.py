"""One MPWR over the Python link and the MPWRST the G474 answers (RealMachine.motor_power). The switch itself, its levels, off-dwell and
state: host/machine/motorsupply.py."""

from __future__ import annotations

from typing import TYPE_CHECKING

from host.link import wire
from host.link.ask import ask as ask_link
from host.base.linkvocab import LinkError

if TYPE_CHECKING:
    from host.link.linkcore import LinkCore

NO_MOTOR = "the G474's firmware has no motor supply switch (flash firmware/g474: fw flash)"


def ask(link: LinkCore, level: int) -> wire.MpwrState:
    """One MPWR (`level` wire.MPWR_ON / MPWR_OFF, or MPWR_QUERY to only ask) and the MPWRST the G474 answers. ValueError: the G474 refused it (its words),
    did not answer (its firmware has no switch: HEALTH's tail says so, or it is not answering), or the link did not carry it."""

    def unanswered(e: LinkError) -> str:
        health = link.health()
        return NO_MOTOR if health and health[-1][1].mpwr is None else f"the G474 did not answer ({e})"

    return ask_link(
        link,
        lambda seq: wire.MpwrCmd(seq, level),
        wire.MpwrState,
        who="power motor",
        cmd="MPWR",
        own="motor power",
        unanswered=unanswered,
    )
