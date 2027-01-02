"""The lamp on the G474's PE3 (firmware/g474/src/hal_pwm.c; the wire's LIGHT and LIGHTST: hwc/motor/wire.py): a level 0-1 is its PWM duty, and the answer is the board's.
It moves nothing (no safety device): any machine state takes it. The rtcore daemon's `light` verb answers it (host/rtclient/machine.py)."""

from __future__ import annotations

import logging
import threading
from contextlib import contextmanager

from hwc.motor import wire
from host.machine.machine import per_mille as _per_mille
from hwc.motor.linkvocab import LIGHT_LEVEL_MAX, LIGHT_QUERY

_WRITE = threading.RLock()


def per_mille(level: float) -> int:
    """The wire's level for a level 0-1."""
    return _per_mille(level, LIGHT_LEVEL_MAX, "light")


def state(s: wire.LightState) -> dict:
    return {"level": s.level / LIGHT_LEVEL_MAX}


def get(machine) -> dict:
    """The lamp's level, as the board says it."""
    return state(machine.light(LIGHT_QUERY))


def set_level(machine, level: float) -> dict:
    """The lamp to `level` (0 off, 1 full), and the level the board answers."""
    with _WRITE:
        return state(machine.light(per_mille(level)))


@contextmanager
def for_calibration(machine):
    """Light the stationary camera target, then restore the previous lamp setting if it is still ours."""
    before = None
    try:
        with _WRITE:
            previous = get(machine)["level"]
            if previous != 1.0:
                before = previous
                if set_level(machine, 1.0)["level"] != 1.0:
                    raise ValueError("calibration lamp did not reach full brightness")
        yield
    finally:
        if before is not None:
            _restore(machine, before)


def _restore(machine, before: float) -> None:
    try:
        with _WRITE:
            if get(machine)["level"] == 1.0 and set_level(machine, before)["level"] != before:
                raise ValueError(f"lamp did not return to {before:g}")
    except (OSError, RuntimeError, ValueError):
        # A completed calibration still stands if its lamp could not be restored, for example on link loss.
        logging.getLogger(__name__).exception("Could not restore the lamp after camera calibration")
