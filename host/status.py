"""What a machine reports to the host each tick (host/machine.py Machine.status), alone so the real link's
codec (host/wire.py) and calibration (host/calib.py) load without the simulator."""

from __future__ import annotations

import math
from dataclasses import dataclass

import numpy as np


@dataclass(frozen=True)
class Status:
    t: np.ndarray  # s, when each drive's encoder was read: G474 time (its TIM's; host/clocksync.py maps it)
    q: np.ndarray  # crank angles, rad (what the encoders say)
    state: str = "on"  # the firmware's (host/firmware.py STATES)
    drives: tuple = ()  # each drive's: on, off, tripped, clearing
    fault: str | None = None
    clearable: bool = False  # a clear would take (stall trips only, or legs left tripped while off)
    now: float = math.nan  # G474 s when it went out
    off: float = math.nan  # G474 s − host tag: its least offset of the host's frames (host/fwplay.py; NaN: none yet)
