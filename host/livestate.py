"""What Live._commit sets on the session from Live._assemble's dict (host/live.py), declared for the checker."""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING

import numpy as np

from balance.camera import Camera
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


def camera_sensor(live: Built, p: Plant):
    """The real camera's `VisionSensor` (vision/cli.py) on the plant's clock, for `live.camera` usb:<index> | video:<file>; one
    for the session (a rebuilt machine keeps the device open)."""
    from vision import cli

    have = getattr(live, "sensor", None)
    if have is not None and not isinstance(have, Sensor):
        return have
    return cli.sensor(live.camera, Camera(p.rig), clock=lambda: getattr(live, "plant", p).t)


class Built:
    camera = "sim"  # where frames come from: "sim" the simulated Sensor, else usb:<index> | video:<file> (vision/cli.py)

    @classmethod
    def pick_camera(cls, argv: list[str]) -> None:
        """`--camera <spec>` taken out of argv and kept; checked now (a typo stops the server here, not at the first frame)."""
        if "--camera" in argv:
            from vision import cli

            i = argv.index("--camera")
            if i + 1 >= len(argv):
                raise SystemExit("--camera needs a value: sim | usb:<i> | video:<f> | camd[:<sock>]")
            cls.camera = argv[i + 1]
            cli.parse(cls.camera)
            del argv[i:i + 2]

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
