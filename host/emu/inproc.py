"""The simulated machine in this process: the MuJoCo plant, the G474's C firmware over it and the PC's tick and USB to it
(host/emu/cmachine.py wired), the host calibrated to it (the magnets' zero error) and the runner stepping them on the plant's clock
(host/runner.py). Its draws come from `rng` in one order: the magnets, the clocks, then the firmware's and the USB's. The one assembly
of the balance lag's fit (host/simtrial.py), the agent page's runs (host/simulate.py) and the tests that drive the machine directly."""

from __future__ import annotations

from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from ..host import Host
from ..machine import machine_clocks
from ..rate import HOST_HZ
from ..runner import Runner
from .cmachine import CMachine, wired

if TYPE_CHECKING:
    from plant.plant import Plant


@dataclass
class Sim:
    plant: Plant
    machine: CMachine
    link: object
    host: Host
    runner: Runner


def assemble(rng: np.random.Generator, ball: str = "golf", fit: dict | None = None, booted: bool = True,
             rate: float = HOST_HZ, belief: str = "lagged", sensor=None) -> Sim:
    """`fit`: a refit drive and inertia ({servo, j0}: host/shadow/plantver.py plant), None nominal. `booted`: on at pose 0; else powered
    up off where it lies (configured: CONFIG, the homing turns)."""
    from ..shadow.plantver import plant as make_plant  # MuJoCo: loaded by whoever assembles one

    abs0 = rng.uniform(0, 2 * np.pi, 6)  # each drive's magnet at pose 0 (0x35)
    clocks, tim = machine_clocks(rng)
    p = make_plant(ball, fit, clocks=clocks, abs0=abs0, powered=booted)
    machine, link = wired(p, tim, rng, booted=booted)
    host = Host(p.rig, rate, belief)
    machine.calibrate_host(host)
    return Sim(p, machine, link, host, Runner(host, machine, sensor, link=link))
