"""The machine behind the host's USB link, as the host sees it.

The PC (host/host.py) and the STM32G474 (docs/hardware/controller-g474.md)
speak crank angles; IK, filtering and safety live on the PC. Per host tick:
    host -> machine  send(q): crank angles, rad (web/kin q[0], MJCF A qpos;
                     0 at pose 0)
    machine -> host  status(): each drive's last encoder read (crank angle,
                     with its own time); rates are the host's to estimate
The firmware turns each crank angle into an F5 frame for its drive (motor
angle = N·(q − q_zero), the leg's sign; speed, acc fixed) and polls the
encoder positions (0x31) at READ_HZ per drive, staggered (controller-g474.md
§3, §5: F5 800 Hz + reads 100 Hz per drive fill a drive's tick budget;
lessons A7: estimate rates from each encoder's own timestamps).

Power (`power(action)`: enable, release, stop, clear) and the machine's
state come with the status: the firmware's states (host/firmware.py), each
drive's, and the fault if any. The host sends crank angles every tick
whatever the state; the firmware acts on them only while on.

SimMachine is that firmware (host/firmware.py G474) over the MuJoCo plant
(balance/plant.py); the STM32 is the other implementation, behind the same
calls. What the host cannot know is the machine's: `zero`, an encoder zero
error per leg (the crank sits at q + zero when its encoder reads q), set
from a mis-leveled pose 0 by `level`, or on a cold machine from the
calibration's error. The drives' load (`take_load`) is a simulator's view
the real machine has no read for: diagnostics beside the interface, not in it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

import numpy as np

from balance.kin import CrankIK
from balance.plant import Plant

from balance.drive import TICK as DRIVE_TICK

from .firmware import TICK as FW_TICK
from .firmware import G474, Calibration

READ_HZ = 100.0  # encoder polls per drive (controller-g474.md §3)
SPEED_RPM = 3000  # F5 speed field: above every speed the host plans for
ACC = 0  # F5 acc: the reference jumps to each target (the host shapes the motion)


@dataclass(frozen=True)
class Status:
    t: np.ndarray  # s, when each drive's encoder was read
    q: np.ndarray  # crank angles, rad (what the encoders say)
    state: str = "on"  # the firmware's (host/firmware.py STATES)
    drives: tuple = ()  # each drive's: on, off, tripped, clearing
    fault: str | None = None
    clearable: bool = False  # a clear would take (stall trips only, or legs left tripped while off)


class Machine(Protocol):
    def send(self, q: np.ndarray) -> None: ...

    def status(self) -> Status: ...

    def power(self, action: str) -> None: ...


class SimMachine:
    """The G474 firmware over the plant: crank angles in, F5 frames out,
    encoders polled. A powered plant is a booted machine, on at pose 0; an
    unpowered one boots from `cal` (default: the true calibration, the
    plant's landing `land`, crank rad) with the drives off."""

    def __init__(self, plant: Plant, speed: float = SPEED_RPM, acc: int = ACC, read_hz: float = READ_HZ,
                 land=None, zero=None, tim=None):
        self.plant = plant
        self.zero = np.zeros(plant.n) if zero is None else np.array(zero, float)  # hidden from the host
        cal = None
        if not any(dv.enabled for dv in plant.drives):
            N = plant.ratio
            abs_zero = np.array([dv.abs0 for dv in plant.drives]) + N * self.zero
            cal = Calibration(abs_zero, np.zeros(plant.n) if land is None else np.asarray(land, float))
        self.fw = G474(plant, cal, speed, acc, read_hz, origin=-self.zero, **({"tim": tim} if tim else {}))

    @property
    def t(self) -> float:
        return self.plant.t

    def level(self, roll: float, pitch: float) -> None:
        """Mis-level pose 0 by (roll, pitch) deg: the encoders' zeros at that pose (a booted machine)."""
        p, fw = self.plant, self.fw
        zero = CrankIK(p.rig).solve([0, 0, 0, roll, pitch, 0], p.q0) - p.q0
        fw.c += self.zero - zero
        self.zero = zero
        fw.t_read[:] = p.t - 1.0  # read again now, as if long ago (no rate from the jump)
        fw._read(np.ones(p.n, bool), reg="pos")
        fw.qd[:] = 0
        fw.target = fw.N * (fw.q - fw.c)
        fw._rewake()

    def send(self, q) -> None:
        self.fw.usb(q)

    def power(self, action: str) -> None:
        self.fw.power(action)

    def status(self) -> Status:
        fw = self.fw
        tripped = "tripped" in fw.drives
        clearable = tripped and (fw.state == "off" or fw.state == "fault" and fw.trip_only)
        return Status(fw.t_read.copy(), fw.q.copy(), fw.state, tuple(fw.drives), fw.fault, clearable)

    def take_load(self) -> np.ndarray:
        """Sim diagnostics: each drive's peak load since the last call (balance/plant.py)."""
        return self.plant.take_load()

    def step(self) -> None:
        self.fw.step()


DRIFT = 0.005  # a drive's clock off by up to ±0.5 % (bench: +0.35 % on one, controller-g474.md §3)
XTAL = 50e-6  # the G474's crystal: its F5 timer off 800 Hz by up to ±50 ppm (beats the host's)


def machine_clocks(rng, n: int = 6) -> tuple[list, tuple]:
    """A machine's clocks, drawn: each drive's (period, phase) (it serves frames off
    its bus on its own tick, balance/drive.py) and the G474's F5 timer's."""
    drives = [(DRIVE_TICK * (1 + rng.uniform(-DRIFT, DRIFT)), rng.uniform(0, DRIVE_TICK)) for _ in range(n)]
    return drives, (FW_TICK * (1 + rng.uniform(-XTAL, XTAL)), rng.uniform(0, FW_TICK))
