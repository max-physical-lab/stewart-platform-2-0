"""The motor supply's switch: the 24 V to the drives, through the G474's PE4 (firmware/g474/core/fw_mpwr.c; the wire's MPWR and MPWRST: host/link/wire.py).

`power motor on|off|ask` (host/contract/verbtable.py; served by host/session/powerverb.py) sends one MPWR and returns the state the G474 answers, never what was
asked. OFF is the strongest stop and is accepted in every state: the G474 takes the drives' silence as the no-reply fault at once. ON is refused by the G474
inside the off-dwell (FW_MPWR_DWELL_S: the bulk capacitor and the drives' restart; an assumption, fw_cfg.h), and the host's own rules (powerverb.py) refuse it
while a mode runs or a drive is on. A refusal is the G474's REPLY ok=0, raised as ValueError with its words. After an ON the G474 boots every drive
again by itself (firmware/g474/core/fw_run.c fw_supply: each leg waits for its own drive's power-up, disables it, takes its origin; `booting`, then `off`):
the host sends nothing, and a session that was waiting for the motor power (host/served/realpowerup.py) is finished by the look that finds every leg reading.
A G474 reset turns the switch off; the hub sends ON again when `on` was what it was asked last (host/safety/supplywant.py).

The G474 does not sense the supply: `supply()` is the switch as the board last said it (the HEALTH tail), 'on' or 'off'; None: a firmware without the switch."""

from __future__ import annotations

from typing import TYPE_CHECKING

from host.link import wire
from host.link.fwcfg import const
from host.link.linkio import LinkBusy, LinkClosed, LinkError

if TYPE_CHECKING:
    from host.link.linkcore import LinkCore

STATES = ("on", "off", "ask")  # the verb's values (`power motor on|off|ask`)
LEVEL = {"on": wire.MPWR_ON, "off": wire.MPWR_OFF, "ask": wire.MPWR_QUERY}
DWELL_S = float(const("MPWR_DWELL_S"))  # the off-dwell the G474 refuses an ON inside (fw_cfg.h FW_MPWR_DWELL_S)
NO_MOTOR = "the G474's firmware has no motor supply switch (flash firmware/g474: fw flash)"


def supply(health: list) -> str | None:
    """'on' or 'off' as the last HEALTH says (`health`: LinkCore.health(), (t, HealthMsg) pairs); None: no HEALTH yet, or one of a firmware without the switch."""
    if not health or health[-1][1].mpwr is None:
        return None
    return "on" if health[-1][1].mpwr.on else "off"


def state(s: wire.MpwrState) -> dict:
    """The board's answer as the page reads it: {on, ms (since it last changed), dwell_ms (the off-dwell left)}."""
    return {"on": s.on, "ms": s.ms, "dwell_ms": s.dwell_ms}


def ask(link: LinkCore, level: int) -> wire.MpwrState:
    """One MPWR (`level` wire.MPWR_ON / MPWR_OFF, or MPWR_QUERY to only ask) and the MPWRST the G474 answers. ValueError: the G474 refused it (its words),
    did not answer (its firmware has no switch: HEALTH's tail says so, or it is not answering), or the link did not carry it."""
    seq = link._next()
    link._mark_waiting(seq)
    try:
        link.write(wire.MpwrCmd(seq, level))
        rep = link._await_answer(seq)
    except (LinkBusy, LinkClosed) as e:
        link._unmark_waiting(seq)
        raise ValueError(f"power motor: not sent ({e})") from e
    except LinkError as e:
        link._unmark_waiting(seq)
        health = link.health()
        raise ValueError(f"power motor: {NO_MOTOR}" if health and health[-1][1].mpwr is None else f"power motor: the G474 did not answer ({e})") from e
    if isinstance(rep, wire.Reply):
        raise ValueError(rep.text if rep.text.startswith("motor power") else f"power motor: {rep.text}")
    if not isinstance(rep, wire.MpwrState):
        raise ValueError(f"power motor: the G474 answered an MPWR with {type(rep).__name__}")
    return rep
