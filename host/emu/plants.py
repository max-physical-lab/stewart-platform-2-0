"""plant/plant.py's machine as the co-simulation world (hwc/motor/emu/world.py) needs it (hwc/motor/emu/plants.py Plant): the platform, the
drives as the numba bank, the real mechanics, for the emulator the host drives (Balance on it, the platform's weight on the legs)."""

from __future__ import annotations

import numpy as np

from hw.ball import BENCH
from hwc.motor.emu.drivelink import DriveLink
from hwc.motor.emu.record import Record


class MujocoPlant:
    """plant/plant.py's Plant, unpowered (a cold machine falls onto its stops), its drives wrapped as links."""

    def __init__(self, abs0, clocks, log: Record, ball: str | None = BENCH, powered: bool = False, **plant_kw):
        from plant.plant import Plant  # the simulator loads only here  # lazy: defers coal/mujoco/numba/scipy

        self._wrap(
            Plant(ball, clocks=clocks, powered=powered, abs0=abs0, **plant_kw), log
        )  # (plant_kw: Plant's own, e.g. vdc)

    @classmethod
    def around(cls, plant, log: Record) -> "MujocoPlant":
        """A Plant the caller built (its ball placed, its drive refit: evals/scenarios.py), made cold (its drives
        off: the firmware boots them)."""
        for dv in plant.drives:
            dv.enabled = False
        mp = cls.__new__(cls)
        mp._wrap(plant, log)
        return mp

    def _wrap(self, plant, log: Record) -> None:
        self.plant = plant
        self.dt, self.n, self.ratio = plant.m.opt.timestep, plant.n, plant.ratio
        self.drives = [DriveLink(i, log, dv) for i, dv in enumerate(plant.drives)]

    @property
    def s(self) -> int:
        return self.plant.s

    @property
    def t(self) -> float:
        return self.plant.t

    def step(self) -> None:
        self.plant.step()

    def run_to(self, s: int) -> None:
        self.plant.run(s)  # (it returns early at a drive's Python callback: a frame on a bus the caller must look at)

    def outputs(self) -> np.ndarray:
        """The encoders' angles from pose 0 (rad): the cranks less the drives' backlash (plant/plant.py `off`; zero for CAD's)."""
        return self.plant.cranks()[0] - self.plant.q0 - self.plant.off

    @property
    def theta(self) -> np.ndarray:
        return self.outputs() * self.ratio
