"""What the six drives sit on, as the co-simulation world (host/emu/world.py) needs it: `drives` (DriveLinks), `t`, `dt`, `s`,
`step()` and `run_to(s)` (steps up to step s, or to the end of a step a drive's Python callback ran in: the MuJoCo plant's kernel batches them), `cranks()` (crank rad from pose 0).

    CrudePlant   a unit inertia on each drive's shaft, held by stops (a jammed leg): fast (the plant's mechanics are not what a
                 firmware test compares), the Python Drive models
    MujocoPlant  plant/plant.py's machine (the platform, the drives as the numba bank): the real mechanics, for the emulator
                 the host drives (Balance on it, the platform's weight on the legs)
"""

from __future__ import annotations

import math
import os
from types import SimpleNamespace

import numpy as np

from hw.ball import BENCH
from hw.drive import Drive
from hw.servo import MACHINE_VDC, load, with_vdc
from host.base.linkvocab import N, RATIO

from .drivelink import DriveLink
from .record import Record


class CrudePlant:
    """Each shaft: a unit inertia driven by the drive's acceleration command, held by stops."""

    def __init__(self, abs0, clocks, theta0, log: Record):
        p, fixed = load()
        self.servo_p = with_vdc(p, fixed, MACHINE_VDC)
        self.dt = self.servo_p["dt"]
        self.n, self.ratio, self.s = N, RATIO, 0
        self.q0 = np.zeros(N)
        self.m = SimpleNamespace(opt=SimpleNamespace(timestep=self.dt))
        self.drives = [DriveLink(i, log, Drive(self.servo_p, None, float(abs0[i]), clocks[i])) for i in range(N)]
        self.theta, self.omega = np.array(theta0, float), np.zeros(N)
        self.lo, self.hi = np.full(N, -np.inf), np.full(N, np.inf)  # stops: a jammed shaft has both on itself

    @property
    def t(self) -> float:
        return self.s * self.dt

    def step(self) -> None:
        t = self.t
        for i, dv in enumerate(self.drives):
            a = dv.step(t, self.theta[i], self.omega[i])
            self.omega[i] += a * self.dt
            self.theta[i] += self.omega[i] * self.dt
            if not self.lo[i] <= self.theta[i] <= self.hi[i]:  # a stop: the shaft stays on it
                self.theta[i], self.omega[i] = min(max(self.theta[i], self.lo[i]), self.hi[i]), 0.0
        self.s += 1

    def run_to(self, s: int) -> None:
        while self.s < s:
            self.step()

    def cranks(self) -> np.ndarray:
        return self.theta / self.ratio


class MujocoPlant:
    """plant/plant.py's Plant, unpowered (a cold machine falls onto its stops), its drives wrapped as links."""

    def __init__(self, abs0, clocks, log: Record, ball: str | None = BENCH, powered: bool = False, **plant_kw):
        from plant.plant import Plant  # the simulator loads only here  # lazy: defers coal/mujoco/numba/scipy

        self._wrap(
            Plant(ball, clocks=clocks, powered=powered, abs0=abs0, **plant_kw), log
        )  # (plant_kw: Plant's own, e.g. vdc)

    @classmethod
    def around(cls, plant, log: Record) -> "MujocoPlant":
        """A Plant the caller built (its ball placed, its drive refit: ident/sim.py, evals/scenarios.py), made cold (its drives
        off: the firmware boots them)."""
        for dv in plant.drives:
            dv.enabled = False
        mp = cls.__new__(cls)
        mp._wrap(plant, log)
        return mp

    def _wrap(self, plant, log: Record) -> None:
        self.plant = plant
        if lean := os.environ.get("HBE_LEAN"):  # PROBE: the base leans: "roll,pitch" deg
            roll, pitch = (math.radians(float(v)) for v in lean.split(","))
            g = float(np.hypot.reduce(plant.m.opt.gravity))
            plant.m.opt.gravity[:] = (g * math.sin(pitch), -g * math.sin(roll), -g * math.sqrt(1 - math.sin(pitch) ** 2 - math.sin(roll) ** 2))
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

    def cranks(self) -> np.ndarray:
        """The encoders' angles from pose 0 (rad): the cranks less the drives' backlash (plant/plant.py `off`; zero for CAD's)."""
        return self.plant.cranks()[0] - self.plant.q0 - self.plant.off

    @property
    def theta(self) -> np.ndarray:
        return self.cranks() * self.ratio


Plant = CrudePlant | MujocoPlant  # what World.p is
