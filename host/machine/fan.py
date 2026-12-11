"""The cooling fan on the G474's PC7 (firmware/g474/core/fw_fan.c, firmware/g474/src/hal_fan.c; the wire's FAN and FANST: host/link/wire.py): one frame to it and the state it answers.
The fan is a MOSFET (LR7843, low side) on a 25 kHz PWM gate; it is no safety device (nothing here looks at power, the lease is the page's own like any other non-motion verb).

The run window (an 11-18 % duty: the fan stops under 11 % and saturates near 18 %, operator 2026-11-14, commit 2937c4f0a) and the start-up kick (a start from off to
under 16 % runs 16 % for a second first) are the firmware's, written once (fw_cfg.h FW_FAN_*): this verb's level is the page's 0-1 *of that window*, sent as per mille, so a
slider never sits where the fan does nothing; 0 is off. The answer is the board's (`pm` the duty its level is, `applied` the duty on the pin now, `kick` while the start-up
runs), never what was asked: the emulated G474 runs the same C core, so it answers the same way."""

from __future__ import annotations

from typing import TYPE_CHECKING

from host.link import wire
from host.link.linkio import LinkBusy, LinkClosed, LinkError

if TYPE_CHECKING:
    from host.link.linkcore import LinkCore

NO_FAN = "the G474's firmware has no fan command (flash firmware/g474: fw flash)"


def per_mille(level: float) -> int:
    """The wire's level for a page level 0-1 (per mille of the window: 0 off, 1000 the top)."""
    if not 0.0 <= level <= 1.0:
        raise ValueError(f"fan: level {level!r}: 0 <= level <= 1")
    return round(level * wire.FAN_LEVEL_MAX)


def state(s: wire.FanState) -> dict:
    """The board's state as the page reads it: {level, pm, duty, applied, kick}: level 0-1 of the window, duty (the target) and applied (the pin now) shares 0-1."""
    return {"level": s.level / wire.FAN_LEVEL_MAX, "pm": s.pm, "duty": s.pm / 1000, "applied": s.duty / 1000, "kick": s.kick}


def ask(link: LinkCore, level: int) -> wire.FanState:
    """One FAN (`level` per mille of the window, or wire.FAN_QUERY to only ask) and the FANST the G474 answers. ValueError: the G474 refused it, did not answer (its firmware has no
    fan: HEALTH's fan tail says so, or it is not answering), or the link did not carry it."""
    seq = link._next()
    link._mark_waiting(seq)
    try:
        link.write(wire.FanCmd(seq, level))
        rep = link._await_answer(seq)
    except (LinkBusy, LinkClosed) as e:
        link._unmark_waiting(seq)
        raise ValueError(f"fan: not sent ({e})") from e
    except LinkError as e:
        link._unmark_waiting(seq)
        health = link.health()
        raise ValueError(f"fan: {NO_FAN}" if health and health[-1][1].fan is None else f"fan: the G474 did not answer ({e})") from e
    if isinstance(rep, wire.Reply):
        raise ValueError(rep.text if rep.text.startswith("fan:") else f"fan: {rep.text}")
    if not isinstance(rep, wire.FanState):
        raise ValueError(f"fan: the G474 answered a FAN with {type(rep).__name__}")
    return rep


def get(machine) -> dict:
    """The fan's state, as the board says it."""
    return state(machine.fan(wire.FAN_QUERY))


def set_level(machine, level: float) -> dict:
    """The fan to `level` (0 off, 1 the top of its window), and the state the board answers."""
    return state(machine.fan(per_mille(level)))
