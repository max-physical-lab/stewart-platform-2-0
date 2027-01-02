"""What a machine's drives sit on, as the co-simulation world (host/emu/world.py) needs it: `Plant` below.

CrudePlant   a unit inertia on each drive's shaft, held by stops (a jammed leg): fast (the plant's mechanics are not what a
             firmware test compares), the Python Drive models
MujocoPlant  plant/plant.py's machine (the platform, the drives as the numba bank): the real mechanics, for the emulator
             the host drives (Balance on it, the platform's weight on the legs)
MjcfPlant    a machine described by an MJCF the caller names (the gimbal's lives in the gimbal's repo): one hinge per drive
"""

from __future__ import annotations

import tomllib
from pathlib import Path
from types import SimpleNamespace
from typing import Protocol

import numpy as np

from hw.ball import BENCH
from hwc.motor.emu.drive import Drive
from hw.params import HOLD_SOLIMP, HOLD_SOLREF
from hw.supply import MACHINE_VDC
from hwc.motor.emu.servo import load, with_vdc

from hwc.motor.emu.drivelink import DriveLink
from hwc.motor.emu.record import Record
from host.base.machines import RATIO


class Plant(Protocol):
    """The drives' shafts and what they move. A step takes each drive's torque command and gives back the shafts: every drive's
    `theta`, `omega` (motor rad, rad/s) are its state at the last step."""

    drives: list[DriveLink]
    dt: float

    @property
    def s(self) -> int: ...  # steps made

    @property
    def t(self) -> float: ...

    @property
    def theta(self) -> np.ndarray: ...

    def step(self) -> None: ...

    def run_to(self, s: int) -> None:
        """Steps toward step `s`, never past it; it may return sooner, after a step whose drive posted a frame."""

    def cranks(self) -> np.ndarray:
        """The output angles, rad from pose 0."""
        ...


def servo_params() -> tuple[dict, dict]:
    """(the drive model's parameters at the machine supply, the bench's fixed values)."""
    p, fixed = load()
    return with_vdc(p, fixed, MACHINE_VDC), fixed


def _links(servo_p: dict, abs0, clocks, log: Record) -> list[DriveLink]:
    return [DriveLink(i, log, Drive(servo_p, None, float(abs0[i]), clocks[i])) for i in range(len(abs0))]


class CrudePlant:
    """Each shaft: a unit inertia driven by the drive's acceleration command, held by stops."""

    def __init__(self, abs0, clocks, theta0, log: Record, ratio: float | np.ndarray = RATIO):
        self.servo_p = servo_params()[0]
        self.dt = self.servo_p["dt"]
        self.n, self.ratio, self.s = len(abs0), ratio, 0
        self.q0 = np.zeros(self.n)
        self.m = SimpleNamespace(opt=SimpleNamespace(timestep=self.dt))
        self.drives = _links(self.servo_p, abs0, clocks, log)
        self.theta, self.omega = np.array(theta0, float), np.zeros(self.n)
        self.lo, self.hi = np.full(self.n, -np.inf), np.full(self.n, np.inf)  # stops: a jammed shaft has both on itself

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

    def cranks(self) -> np.ndarray:
        """The encoders' angles from pose 0 (rad): the cranks less the drives' backlash (plant/plant.py `off`; zero for CAD's)."""
        return self.plant.cranks()[0] - self.plant.q0 - self.plant.off

    @property
    def theta(self) -> np.ndarray:
        return self.cranks() * self.ratio


class MjcfPlant:
    """The MJCF at `path`, leg i being the hinge of its actuator i. The actuators are off (the drive models are the servo); a
    drive's torque is ratio x rotor inertia x its acceleration command, on the joint. Gravity, link inertia and the rotors
    (armature) are the model's own. The machine's axes turn endlessly: joint ranges are switched off. `joints`: the toml of
    what the model lacks (friction_nm, damping_nms by leg; they replace the model's)."""

    def __init__(self, path: str | Path, abs0, clocks, log: Record, ratio: tuple[float, ...], joints: Path):
        import mujoco  # lazy: only a machine with a model of its own loads it

        servo_p, fixed = servo_params()
        self.m = mujoco.MjModel.from_xml_path(str(path))
        if self.m.nu != len(ratio):
            raise ValueError(f"{path}: {self.m.nu} actuators for {len(ratio)} drives")
        self.m.opt.timestep = self.dt = servo_p["dt"]
        self.m.opt.disableflags |= int(mujoco.mjtDisableBit.mjDSBL_ACTUATION)
        self.d, self.n, self.s = mujoco.MjData(self.m), self.m.nu, 0
        self.ratio, self.j0 = np.array(ratio), fixed["j0"]
        jnt = self.m.actuator_trnid[:, 0]
        self.adr, self.dof = self.m.jnt_qposadr[jnt], self.m.jnt_dofadr[jnt]
        self.m.jnt_limited[jnt] = 0
        added = tomllib.loads(joints.read_text())
        self.m.dof_frictionloss[self.dof] = added["friction_nm"]
        self.m.dof_damping[self.dof] = added["damping_nms"]
        self.m.dof_solref[self.dof], self.m.dof_solimp[self.dof] = (
            HOLD_SOLREF,
            HOLD_SOLIMP,
        )  # (stiff: friction holds, no creep)
        self.drives = _links(servo_p, abs0, clocks, log)
        self._mj_step = mujoco.mj_step

    @property
    def t(self) -> float:
        return self.s * self.dt

    def step(self) -> None:
        t, d = self.t, self.d
        for dv, n, q, v in zip(self.drives, self.ratio, self.adr, self.dof, strict=True):
            d.qfrc_applied[v] = n * self.j0 * dv.step(t, n * d.qpos[q], n * d.qvel[v])
        self._mj_step(self.m, d)
        self.s += 1

    def run_to(self, s: int) -> None:
        if self.s < s:
            self.step()

    def cranks(self) -> np.ndarray:
        return self.d.qpos[self.adr].copy()

    @property
    def theta(self) -> np.ndarray:
        return self.cranks() * self.ratio
