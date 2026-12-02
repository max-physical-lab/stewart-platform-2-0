"""The shadow's machine: the C firmware (host/emu/cmachine.py, the G474's own code and its drives on
the buses) over a ball-less Plant, booted and on at pose 0. It speaks the real host's encoder frame (q = crank − cal, the real
STATUS.q's: `cal` the real host's calibration): the C machine reads in its own (q = crank − its magnets' zero error), so `send`
adds the difference and `status` takes it off; a new `cal` (a rezero or ORIGIN on the real machine) changes only that
difference (`set_zero`: nothing moves). Imported only by the shadow's child process (host/shadow/engine.py): it loads MuJoCo."""

from __future__ import annotations

import dataclasses

import numpy as np

from plant.plant import Plant
from plant.whatif import set_j0
from host.emu.cmachine import CMachine, wired
from host.emu.record import KEEP
from host.link.wiremsg import Status
from host.machine.machine import machine_clocks


class ShadowMachine:
    """A CMachine in the real host's encoder frame (the Runner's machine: the rest is the CMachine's)."""

    def __init__(self, m: CMachine, cal=None):
        self.m, self.plant = m, m.plant
        self.pre_step, self.post_step, self.idle_until = m.pre_step, m.post_step, m.idle_until
        self.power = m.power
        self.own = np.array(m.calib.zero, float)  # the C machine's frame: q = crank − own
        self.set_zero(np.zeros(6) if cal is None else cal)

    def set_zero(self, cal) -> None:
        """The real host's encoder zero error (crank rad, 6) from now on: the frame `send` and `status` speak."""
        self.zero = np.asarray(cal, float).copy()

    def send(self, q, t: float | None = None) -> None:
        self.m.send(np.asarray(q, float) + self.zero - self.own, t)

    def status(self) -> Status:
        st = self.m.status()
        return dataclasses.replace(st, q=st.q - (self.zero - self.own))

    @property
    def t(self) -> float:
        return self.m.t

    # (the machine's facts, the C machine's: host/machine/machine.py MachineView)
    @property
    def has_firmware(self) -> bool:
        return self.m.has_firmware

    def health(self) -> list:
        return self.m.health()

    @property
    def qok(self) -> int:
        return self.m.qok

    @property
    def lost(self) -> str | None:
        return self.m.lost

    @property
    def hold_enable(self) -> str | None:
        return self.m.hold_enable


def build(rng: np.random.Generator, *, cal=None, servo: dict | None = None, j0: float | None = None) -> tuple[Plant, ShadowMachine]:
    """A booted shadow at pose 0 on clocks drawn from rng; `cal` (crank rad, 6): the real host's encoder zero error.
    `servo`/`j0`: the calibrated plant (host/shadow/plantver.py); None: the nominal one."""
    clocks, tim = machine_clocks(rng)
    abs0 = rng.uniform(0, 2 * np.pi, 6)
    p = Plant(None, clocks=clocks, abs0=abs0) if servo is None else Plant(None, clocks=clocks, abs0=abs0, servo=servo)
    if j0 is not None:
        set_j0(p, j0)
    m, _ = wired(p, tim, rng, keep=KEEP)  # the REAL hub's shadow runs for days: bounded records  # (its Link is the live session's USB model: the shadow is fed the real link's bytes instead)
    return p, ShadowMachine(m, cal)


def encoders(p: Plant, machine: ShadowMachine) -> np.ndarray:
    """The shadow's encoder truth now (crank rad from pose 0, minus the real host's zero error): what its STATUS.q would read."""
    return p.cranks()[0] - p.q0 - machine.zero
