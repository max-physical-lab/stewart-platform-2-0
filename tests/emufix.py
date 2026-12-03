"""The emulator sessions the tests open: a crude-plant cold machine (the calibration tests) and a booted one (the stall and link tests).

One owner for the `Session.open` arguments, so a test module keeps only the fixture scope it needs (`SCALE` is the emulator's time scale)."""

import os

from host.served.realsession import Session
from host.session import machsel

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))  # 1.0: the wall clock itself (a timing run; the emulator must keep up)


def crude_session() -> Session:
    """A cold emulator with the crude plant at scale 0.25, not prepared: the caller closes it."""
    return Session.open(machsel.parse("emu"), scale=0.25, emu={"plant": "crude", "seed": 3}, prepare=False)


def booted_session(scale: float = SCALE) -> Session:
    """An emulator already booted (seed 3): the caller closes it."""
    return Session.open(machsel.parse("emu"), scale=scale, emu={"booted": True, "seed": 3})
