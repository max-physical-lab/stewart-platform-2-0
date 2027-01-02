"""plant/plant.py's machine as the co-simulation world (hwc/motor/emu/world.py) needs it (hwc/motor/emu/plants.py Plant): the platform, the
drives as the numba bank, the real mechanics, for the emulator the host drives (Balance on it, the platform's weight on the legs)."""

from __future__ import annotations

import math

import numpy as np

from hw.ball import BENCH
from hwc.motor.emu.drivelink import DriveLink
from hwc.motor.emu.record import Record

LOOK_S = 0.01  # plant s between two looks for the machine's parts meeting each other
NEAR = 0.002  # m: their contacts are simulated from this close on (before they touch, up to 0.2 m/s between them)
# rad, m: a machine no further than this from where it was last looked at needs no new look (at 0.2 m from a joint, under half of NEAR)
MOVED = 0.004


class MujocoPlant:
    """plant/plant.py's Plant, unpowered (a cold machine falls onto its stops), its drives wrapped as links."""

    def __init__(self, abs0, clocks, log: Record, ball: str | None = BENCH, powered: bool = False, **plant_kw):
        from plant.plant import Plant  # the simulator loads only here  # lazy: defers coal/mujoco/numba/scipy

        self._wrap(
            Plant(ball, clocks=clocks, powered=powered, abs0=abs0, **plant_kw), log
        )  # (plant_kw: Plant's own, e.g. vdc)
        from plant.apart import Apart  # lazy: as Plant above

        # the search for the parts' contacts with each other is most of a MuJoCo step, and few are ever near another
        self.apart = Apart(self.plant)
        m = self.plant.m
        self._parts = np.ones(m.nq, bool)  # the qpos that move the machine's parts: not the ball's
        if self.plant.ball:
            ball = int(m.joint("ball").qposadr[0])
            self._parts[ball : ball + 7] = False
        self._watch()

    @classmethod
    def around(cls, plant, log: Record) -> "MujocoPlant":
        """A Plant the caller built (its ball placed, its drive refit: evals/scenarios.py), made cold (its drives
        off: the firmware boots them)."""
        for dv in plant.drives:
            dv.enabled = False
        mp = cls.__new__(cls)  # (its contacts as the caller set them: evals/scenarios.py has its own Apart)
        mp._wrap(plant, log)
        return mp

    def _wrap(self, plant, log: Record) -> None:
        self.plant = plant
        self.dt, self.n, self.ratio = plant.m.opt.timestep, plant.n, plant.ratio
        self.drives = [DriveLink(i, log, dv) for i, dv in enumerate(plant.drives)]
        self.apart, self._looked, self._look_at = None, None, math.inf

    def _watch(self) -> None:
        """Contacts searched among the parts that are near another, not among the rest."""
        self._look_at = self.plant.s + round(LOOK_S / self.dt)
        qpos = self.plant.d.qpos[self._parts]
        if self._looked is not None and np.abs(qpos - self._looked).max() < MOVED:
            return
        self._looked = qpos.copy()
        assert self.apart is not None  # (_look_at is finite only with one)
        near = np.zeros(self.plant.m.ngeom, bool)
        near[np.array(self.apart.pairs(NEAR), int).ravel()] = True
        self.apart.search(near)

    @property
    def s(self) -> int:
        return self.plant.s

    @property
    def t(self) -> float:
        return self.plant.t

    def step(self) -> None:
        self.plant.step()
        if self.plant.s >= self._look_at:
            self._watch()

    def run_to(self, s: int) -> None:
        while self.plant.s < s:
            stop = min(s, self._look_at)
            self.plant.run(stop)
            if self.plant.s >= self._look_at:
                self._watch()
            if self.plant.s < stop:  # (a drive's Python callback: a frame on a bus the caller must look at)
                return

    def outputs(self) -> np.ndarray:
        """The encoders' angles from pose 0 (rad): the cranks less the drives' backlash (plant/plant.py `off`; zero for CAD's)."""
        return self.plant.cranks()[0] - self.plant.q0 - self.plant.off

    @property
    def theta(self) -> np.ndarray:
        return self.outputs() * self.ratio
