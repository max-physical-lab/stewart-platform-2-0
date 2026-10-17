"""The machine behind the host's USB link, as the host sees it.

The PC (host/host.py) and the STM32G474 (docs/hardware/controller-g474.md)
speak crank angles; IK, filtering and safety live on the PC. Per host tick:
    host -> machine  send(q): crank angles, rad (web/kin q[0], MJCF A qpos;
                     0 at home)
    machine -> host  status(): the last encoder read (crank angles and rates,
                     with its time) and the drives' load
The firmware turns each crank angle into an F5 frame for its drive (motor
angle = N·(q − q_home), the leg's sign; speed, acc fixed) and polls the
encoders at READ_HZ (controller-g474.md §3: F5 800 Hz + reads 100 Hz per
drive fill a drive's tick budget).

SimMachine is that firmware over the MuJoCo plant (balance/plant.py); the
STM32 is the other implementation, behind the same two calls. What the host
cannot know is the machine's: `zero`, an encoder zero error per leg (the
crank sits at q + zero when its encoder reads q), set from a mis-leveled
home by `level`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np

from balance.kin import CrankIK, HOME
from balance.plant import Plant

READ_HZ = 100.0  # encoder polls per drive (controller-g474.md §3)
SPEED_RPM = 3000  # F5 speed field: above every speed the host plans for
ACC = 0  # F5 acc: the reference jumps to each target (the host shapes the motion)


@dataclass(frozen=True)
class Status:
    t: float  # s, when the encoders were read
    q: np.ndarray  # crank angles, rad (what the encoders say)
    qd: np.ndarray  # crank rates, rad/s
    load: np.ndarray  # peak drive load since the last status (1 = saturated); zeros if unknown


class Machine(Protocol):
    def send(self, q: np.ndarray) -> None: ...

    def status(self) -> Status: ...


class SimMachine:
    """Firmware over the plant: crank angles in, F5 frames out, encoders polled."""

    def __init__(self, plant: Plant, speed: float = SPEED_RPM, acc: int = ACC, read_hz: float = READ_HZ):
        self.plant, self.speed, self.acc = plant, speed, acc
        self.zero = np.zeros(plant.n)  # rad: encoder zero error, hidden from the host
        self.read_every = round(1 / (read_hz * plant.m.opt.timestep))
        self._read = None
        self._poll()

    @property
    def t(self) -> float:
        return self.plant.t

    def level(self, roll: float, pitch: float) -> None:
        """Mis-level home by (roll, pitch) deg: the encoders' zeros at that pose."""
        self.zero = CrankIK(self.plant.rig).solve([0, 0, 0, roll, pitch, 0], HOME) - self.plant.q0

    def send(self, q) -> None:
        p = self.plant
        p.f5(p.ratio * (np.asarray(q, float) + self.zero - p.q0), self.speed, self.acc)

    def _poll(self) -> None:
        q, qd = self.plant.cranks()
        self._read = (self.plant.t, q - self.zero, qd)

    def status(self) -> Status:
        t, q, qd = self._read
        return Status(t, q.copy(), qd.copy(), self.plant.take_load())

    def step(self) -> None:
        self.plant.step()
        if self.plant.s % self.read_every == 0:
            self._poll()
