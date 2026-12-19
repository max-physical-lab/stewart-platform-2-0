"""The cooling fan on the G474's PC7 (firmware/g474/core/fw_fan.c, firmware/g474/src/hal_pwm.c; the wire's FAN and FANST: host/link/wire.py): the page's
level, the board's answer, on any machine that has a fan (the rtcore daemon's `fan` verb: host/rtclient/machine.py).
The fan is a MOSFET (LR7843, low side) on a 25 kHz PWM gate; it is no safety device (nothing here looks at power, the lease is the page's own like any other non-motion verb).

The run window (an 11-18 % duty: the fan stops under 11 % and saturates near 18 %, operator 2026-11-14, commit 2937c4f0a) and the start-up kick (a start from off to
under 16 % runs 16 % for a second first) are the firmware's, written once (fw_cfg.h FW_FAN_*): this verb's level is the page's 0-1 *of that window*, sent as per mille, so a
slider never sits where the fan does nothing; 0 is off. The answer is the board's (`pm` the duty its level is, `applied` the duty on the pin now, `kick` while the start-up
runs), never what was asked. The Python wire's `ask` (host/link/ask.py) retired with the Python runner (#1303)."""

from __future__ import annotations

from host.link import wire
from host.machine.machine import per_mille as _per_mille


def per_mille(level: float) -> int:
    """The wire's level for a page level 0-1 (per mille of the window: 0 off, 1000 the top)."""
    return _per_mille(level, wire.FAN_LEVEL_MAX, "fan")


def state(s: wire.FanState) -> dict:
    """The board's state as the page reads it: {level, pm, duty, applied, kick}: level 0-1 of the window, duty (the target) and applied (the pin now) shares 0-1."""
    return {
        "level": s.level / wire.FAN_LEVEL_MAX,
        "pm": s.pm,
        "duty": s.pm / 1000,
        "applied": s.duty / 1000,
        "kick": s.kick,
    }


def get(machine) -> dict:
    """The fan's state, as the board says it."""
    return state(machine.fan(wire.FAN_QUERY))


def set_level(machine, level: float) -> dict:
    """The fan to `level` (0 off, 1 the top of its window), and the state the board answers."""
    return state(machine.fan(per_mille(level)))
