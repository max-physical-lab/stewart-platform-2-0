"""What Live._commit sets on the session from Live._assemble's dict (host/live.py), declared for the checker."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from balance.control import ControlSpec
from balance.plant import Plant
from balance.sensor import Sensor

from .host import Host
from .firmware import Calibration
from .motion import Motion
from .runner import Runner
from .safety import Safety

if TYPE_CHECKING:
    from .disturb import Disturber


class Built:
    ball: str
    keep: Path | None  # where it is kept across a server restart (host/snapshot.py; the server's), or not
    plant: Plant
    host: Host
    sensor: Sensor
    runner: Runner
    motion: Motion
    lag: float
    safety: Safety  # None only before the first build (Live reads it with getattr)
    built: tuple | None
    landed: dict
    cal: Calibration | None
    spec: ControlSpec
    mode: str
    target_by: object  # the page whose target it is
    resynced: int
    entering: np.ndarray | None
    held: np.ndarray | None
    throw: dict | None
    rt: float
    rt_sim: float
    rt_wall: float
    rt_max: float | None
    rt_adv: float
    rt_over: float
    rt_emit: float
    rt_chunks: int
    disturber: Disturber | None  # host/disturb.py of(): made at its first use (getattr)
