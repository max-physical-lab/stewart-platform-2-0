"""The lamp on the G474's PE3 (firmware/g474/src/hal_pwm.c; the wire's LIGHT and LIGHTST: host/link/wire.py): a level 0-1 is its PWM duty, and the answer is the board's.
It moves nothing (no safety device): any machine state takes it."""

from __future__ import annotations

from typing import TYPE_CHECKING

from host.link import wire
from host.link.ask import ask as ask_link
from host.link.ask import per_mille as per_mille_of

if TYPE_CHECKING:
    from host.link.linkcore import LinkCore

NO_LIGHT = "no answer: the G474's firmware may have no light command (flash firmware/g474: fw flash)"


def per_mille(level: float) -> int:
    """The wire's level for a level 0-1."""
    return per_mille_of(level, wire.LIGHT_LEVEL_MAX, "light")


def state(s: wire.LightState) -> dict:
    return {"level": s.level / wire.LIGHT_LEVEL_MAX}


def ask(link: LinkCore, level: int) -> wire.LightState:
    """One LIGHT (`level` per mille, or wire.LIGHT_QUERY to only ask) and the LIGHTST the G474 answers. ValueError: refused, not answered, or not carried."""
    return ask_link(
        link,
        lambda seq: wire.LightCmd(seq, level),
        wire.LightState,
        who="light",
        cmd="LIGHT",
        own="light:",
        unanswered=lambda e: f"{NO_LIGHT} ({e})",
    )


def get(machine) -> dict:
    """The lamp's level, as the board says it."""
    return state(machine.light(wire.LIGHT_QUERY))


def set_level(machine, level: float) -> dict:
    """The lamp to `level` (0 off, 1 full), and the level the board answers."""
    return state(machine.light(per_mille(level)))
