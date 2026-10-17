"""The machine behind the host's USB link, as the host sees it.

The PC (host/host.py) and the STM32G474 (docs/hardware/controller-g474.md)
speak crank angles; IK, filtering and safety live on the PC. Per host tick:
    host -> machine  send(q): crank angles, rad (web/kin q[0], MJCF A qpos;
                     0 at home)
    machine -> host  status(): each drive's last encoder read (crank angle
                     and rate, with its own time) and the drives' load
The firmware turns each crank angle into an F5 frame for its drive (motor
angle = N·(q − q_home), the leg's sign; speed, acc fixed) and polls the
encoders at READ_HZ per drive, staggered (controller-g474.md §3, §5: F5
800 Hz + reads 100 Hz per drive fill a drive's tick budget; lessons A7:
estimate with each encoder's own timestamps).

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

from balance.kin import CrankIK
from balance.plant import Plant

READ_HZ = 100.0  # encoder polls per drive (controller-g474.md §3)
SPEED_RPM = 3000  # F5 speed field: above every speed the host plans for
ACC = 0  # F5 acc: the reference jumps to each target (the host shapes the motion)


@dataclass(frozen=True)
class Status:
    t: np.ndarray  # s, when each drive's encoder was read
    q: np.ndarray  # crank angles, rad (what the encoders say)
    qd: np.ndarray  # crank rates, rad/s
    load: np.ndarray  # peak drive load since the last status (1 = saturated); zeros if unknown

    def at(self, t: float) -> np.ndarray:
        """Crank angles carried to time t at the rates read."""
        return self.q + self.qd * (t - self.t)


class Machine(Protocol):
    def send(self, q: np.ndarray) -> None: ...

    def status(self) -> Status: ...


class SimMachine:
    """Firmware over the plant: crank angles in, F5 frames out, encoders polled."""

    def __init__(self, plant: Plant, speed: float = SPEED_RPM, acc: int = ACC, read_hz: float = READ_HZ):
        self.plant, self.speed, self.acc = plant, speed, acc
        self.zero = np.zeros(plant.n)  # rad: encoder zero error, hidden from the host
        every = round(1 / (read_hz * plant.m.opt.timestep))  # plant steps between a drive's reads
        self.slot = (np.arange(plant.n) * every // plant.n, every)  # drive i reads at s % every == slot_i
        q, qd = plant.cranks()
        self._t, self._q, self._qd = np.full(plant.n, plant.t), q - self.zero, qd

    @property
    def t(self) -> float:
        return self.plant.t

    def level(self, roll: float, pitch: float) -> None:
        """Mis-level home by (roll, pitch) deg: the encoders' zeros at that pose."""
        p = self.plant
        self.zero = CrankIK(p.rig).solve([0, 0, 0, roll, pitch, 0], p.q0) - p.q0
        self._q = p.cranks()[0] - self.zero

    def send(self, q) -> None:
        p = self.plant
        p.f5(p.ratio * (np.asarray(q, float) + self.zero - p.q0), self.speed, self.acc)

    def status(self) -> Status:
        return Status(self._t.copy(), self._q.copy(), self._qd.copy(), self.plant.take_load())

    def step(self) -> None:
        p = self.plant
        p.step()
        due = p.s % self.slot[1] == self.slot[0]
        if due.any():
            q, qd = p.cranks()
            self._t[due], self._q[due], self._qd[due] = p.t, (q - self.zero)[due], qd[due]
