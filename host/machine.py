"""The machine behind the host's USB link, as the host sees it.

The PC (host/host.py) and the STM32G474 (docs/hardware/controller-g474.md)
speak crank angles; IK, filtering and safety live on the PC. Per host tick:
    host -> machine  send(q): crank angles, rad (q[0], MJCF A qpos;
                     0 at pose 0)
    machine -> host  status(): each drive's last encoder read (crank angle,
                     with its own time); rates are the host's to estimate
The firmware turns each crank angle into an F5 frame for its drive (motor
angle = N·(q − q_zero), the leg's sign; speed, acc fixed) and polls the
encoder positions, staggered (controller-g474.md §3, §5; lessons A7:
estimate rates from each encoder's own timestamps).

Power (`power(action)`: enable, release, stop, clear) and the machine's
state come with the status: the firmware's states (host/link/wire.py STATES),
each drive's, and the fault if any. The host sends crank angles every tick
whatever the state; the firmware acts on them only while on.

The firmware is the G474's C (firmware/g474/core): on the board, and over the
MuJoCo plant in host/emu/cmachine.py CMachine (the simulated machine; the
Python firmware that preceded it was retired in E4, 12-01). Its constants are
fw_cfg.h's (host/link/fwcfg.py const).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Protocol

import numpy as np

from plant.drive import TICK as DRIVE_TICK
from plant.servo import RPM_MAX  # noqa: F401 — the host's default motor-speed cap (plant/servo.py), re-exported for host/

from .link.fwcfg import const

FW_TICK = const("TICK")  # s: the G474's F5 timer
ACC = 0  # F5 acc: the reference jumps to each target (the host shapes the motion)


@dataclass(frozen=True)
class Status:
    t: np.ndarray  # s, when each drive's encoder was read: G474 time (its TIM's; host/link/clocksync.py maps it)
    q: np.ndarray  # crank angles, rad (what the encoders say)
    state: str = "on"  # the firmware's (host/link/wire.py STATES)
    drives: tuple = ()  # each drive's: on, off, tripped, clearing
    fault: str | None = None
    clearable: bool = False  # a clear would take (stall trips only, or legs left tripped while off)
    now: float = math.nan  # G474 s when it went out
    off: float = math.nan  # G474 s − host tag: its least offset of the host's frames (fw_play.c; NaN: none yet)


class Machine(Protocol):
    def send(self, q: np.ndarray, t: float | None = None) -> None: ...

    def status(self) -> Status: ...

    def power(self, action: str) -> None: ...

    has_firmware: bool  # True: a G474 answers (its health() frames are the machine's); the simulation has none

    def health(self) -> list: ...  # [(host s, wire.HealthMsg)] the G474's diagnostic frames, oldest first


DRIFT = 0.005  # a drive's clock off by up to ±0.5 % (bench: +0.35 % on one, controller-g474.md §3)
XTAL = 50e-6  # the G474's crystal: its F5 timer off 800 Hz by up to ±50 ppm (beats the host's)


def machine_clocks(rng, n: int = 6) -> tuple[list, tuple]:
    """A machine's clocks, drawn: each drive's (period, phase) (it serves frames off
    its bus on its own tick, plant/drive.py) and the G474's F5 timer's."""
    drives = [(DRIVE_TICK * (1 + rng.uniform(-DRIFT, DRIFT)), rng.uniform(0, DRIVE_TICK)) for _ in range(n)]
    return drives, (FW_TICK * (1 + rng.uniform(-XTAL, XTAL)), rng.uniform(0, FW_TICK))
