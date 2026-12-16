"""The simulated machine in this process: the MuJoCo plant, the G474's C firmware over it and the PC's tick and USB to it
(host/emu/cmachine.py wired), the host calibrated to it (the magnets' zero error) and the runner stepping them on the plant's clock
(host/session/runner.py). Its draws come from `rng` in one order: the magnets, the clocks, then the firmware's and the USB's. The one assembly
of the balance lag's fit and the balance trial (host/session/simtrial.py), the agent page's runs (host/session/simulate.py), the identification's simulated
machine (ident/sim.py) and the tests that drive the machine directly."""

from __future__ import annotations

import os
import shutil
import tempfile
import weakref
from dataclasses import dataclass
from typing import TYPE_CHECKING

import numpy as np

from host.session.host import Host
from host.machine.machine import machine_clocks
from host.base.rate import HOST_HZ
from host.safety.lastpose import Keeper
from host.session.runner import Runner
from hw.ball import BENCH
from ..emu.cmachine import CMachine, machine_around, wired
from ..emu.record import KEEP

if TYPE_CHECKING:
    from plant.plant import Plant


@dataclass
class Sim:
    plant: Plant
    machine: CMachine
    link: object
    host: Host
    runner: Runner


def gate_of(machine: CMachine) -> Keeper:
    """The Enable gate of the real machine on a simulated one (#343): the hubs' Keeper (host/safety/lastpose.py), its reference in a state
    directory of this machine's own, removed with it. The machine's boot seeds the reference from the truth (CMachine.configure), and the
    Enable it makes is judged against it as REAL's is against its last stop."""
    state = tempfile.mkdtemp(prefix="sim-state-")
    weakref.finalize(machine, shutil.rmtree, state, True)
    return Keeper(machine, os.path.join(state, "last_pose.json"))


def make_plant(ball, fit: dict | None, **kw):
    """The sim hub's plant: nominal for fit None, else Plant with the fit's servo and inertia."""
    from plant.plant import Plant  # MuJoCo: loaded by whoever assembles one, not at this module's import
    from plant.whatif import set_j0

    if fit is None:
        return Plant(ball, **kw)
    p = Plant(ball, servo=fit["servo"], **kw)
    if fit["j0"] is not None:
        set_j0(p, fit["j0"])
    return p


def assemble(
    rng: np.random.Generator,
    ball: str = BENCH,
    fit: dict | None = None,
    booted: bool = True,
    rate: float = HOST_HZ,
    belief: str = "lagged",
    sensor=None,
    *,
    plant: Plant | None = None,
    level: tuple | None = None,
    events=(),
    usb: bool = True,
    zero=None,
    cam_off=None,
    host_cal=None,
    keep: int | None = KEEP,
    eager: bool = False,
) -> Sim:
    """`fit`: a refit drive and inertia ({servo, j0}), None nominal. `booted`: on at pose 0; else powered
    up off where it lies (configured: CONFIG, the homing turns).
    `plant`: a plant the caller built (its magnets and clocks are its own; `ball` and `fit` unused), not yet stepped if booted.
    `level`: (roll, pitch) deg, pose 0's hidden mis-level, before the boot (host/emu/cmachine.py CMachine.level); None: none.
    `events`: [(t, fn(plant))] disturbances (host/session/runner.py). `usb`: False drops the USB model: the host's tick reaches the machine at once
    (the lumped run, host/session/simtrial.py), True the link of host/link/usb.py. `sensor` is the camera the runner reads (None: none).
    The host's calibration is the machine's own (calibrate_host) unless `host_cal` gives one (the identification's, None: the machine's).
    `zero` (crank rad, 6): the encoders' zero error the host is not told, set after that calibration so it never sees it; `cam_off`:
    the sensor's hidden offset from the rig's (host/cal/extrinsics.py moved), applied to `sensor` likewise. Both are the truth an
    identification run is judged against (ident/sim.py World); with neither, this is the machine as the host has it.
    `keep`: the machine's records' bound (host/emu/record.py KEEP; None: every entry, for a reader of the whole run).
    `eager`: a lumped machine (usb False) boots now, before the runner is made, instead of at its first call. Lazily it boots inside the
    first run's window: the boot's plant seconds (~6.3 s measured, #556) then pass before the first host tick, and a run shorter than that
    records no tick at all. The runner's clock starts at the booted machine (its first tick is the run's first)."""
    if plant is None:
        abs0 = rng.uniform(0, 2 * np.pi, 6)  # each drive's magnet at pose 0 (0x35)
        clocks, tim = machine_clocks(rng)
        p = make_plant(ball, fit, clocks=clocks, abs0=abs0, powered=booted)
    else:
        _, tim = machine_clocks(rng)  # the G474's F5 timer (its drives' clocks are the plant's own)
        p = plant
    if usb:
        machine, link = wired(
            p, tim, rng, booted=booted, level=level, keep=keep, gate=gate_of
        )  # a hub's machine runs for days: bounded records
    else:  # the lumped machine: booted lazily at its first call, as CMachine(plant=…) has always been
        machine, link = (
            machine_around(p, tim, 0, booted, level, keep=keep, gate=gate_of),
            None,
        )  # seed 0: the lumped runs' machine as it has always been
    host = Host(p.rig, rate, belief)
    machine.calibrate_host(host)
    if (
        zero is not None
    ):  # after the host's calibration: the hidden zero error is not in it (CMachine.set_zero: before the boot)
        machine.set_zero(zero)
    if sensor is not None and cam_off is not None:
        from ..sense.geometry import moved

        sensor.cam = moved(sensor.cam, cam_off)
    if host_cal is not None:
        host.cal = np.asarray(host_cal, float)
        host.trim = host.cal.copy()
    if eager and booted:  # (after the calibration and the hidden zero: a booted G474 refuses set_zero)
        machine.boot()
    return Sim(p, machine, link, host, Runner(host, machine, sensor, events, link=link))
