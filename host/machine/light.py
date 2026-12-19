"""The lamp on the G474's PE3 (firmware/g474/src/hal_pwm.c; the wire's LIGHT and LIGHTST: host/link/wire.py): a level 0-1 is its PWM duty, and the answer is the board's.
It moves nothing (no safety device): any machine state takes it. The rtcore daemon's `light` verb answers it (host/rtclient/machine.py)."""

from __future__ import annotations

from host.link import wire
from host.machine.machine import per_mille as _per_mille


def per_mille(level: float) -> int:
    """The wire's level for a level 0-1."""
    return _per_mille(level, wire.LIGHT_LEVEL_MAX, "light")


def state(s: wire.LightState) -> dict:
    return {"level": s.level / wire.LIGHT_LEVEL_MAX}


def get(machine) -> dict:
    """The lamp's level, as the board says it."""
    return state(machine.light(wire.LIGHT_QUERY))


def set_level(machine, level: float) -> dict:
    """The lamp to `level` (0 off, 1 full), and the level the board answers."""
    return state(machine.light(per_mille(level)))
