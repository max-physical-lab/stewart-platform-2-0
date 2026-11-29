"""The shadow's machine (docs/unify-plan/05 P2.3): the simulator the sim playground runs (host/machine.py SimMachine on a
ball-less Plant), booted and on at pose 0, its F5 speed pinned to the C firmware's. `wired` defaults to the host's cap
(RPM_MAX, 2500) and host/machine.py is in the signed closure: the shadow passes the real firmware's speed itself
(firmware/g474/core/fw_cfg.h FW_F5_RPM, tests/test_shadow_speed.py). Its encoders' zero error is the real host's
calibration (host.cal), so its encoder readings are in the real STATUS.q's frame: q_enc = crank − zero.
Imported only by the shadow's child process (host/shadow/engine.py): it loads MuJoCo."""

from __future__ import annotations

import numpy as np

from balance.plant import Plant
from balance.servo import F5_RPM_MAX
from balance.whatif import set_j0
from host.machine import SimMachine, machine_clocks, wired

SHADOW_F5_RPM = F5_RPM_MAX  # = firmware/g474/core/fw_cfg.h FW_F5_RPM (3000)


def build(rng: np.random.Generator, *, cal=None, servo: dict | None = None, j0: float | None = None) -> tuple[Plant, SimMachine]:
    """A booted, powered shadow at pose 0 on clocks drawn from rng; `cal` (crank rad, 6): the real host's encoder zero error.
    `servo`/`j0`: the calibrated plant (host/shadow/plantver.py); None: the nominal one."""
    clocks, tim = machine_clocks(rng)
    abs0 = rng.uniform(0, 2 * np.pi, 6)
    p = Plant(None, clocks=clocks, abs0=abs0) if servo is None else Plant(None, clocks=clocks, abs0=abs0, servo=servo)
    if j0 is not None:
        set_j0(p, j0)
    machine, _ = wired(p, tim, rng, speed=SHADOW_F5_RPM)  # (its Link is the live session's USB model: the shadow has none)
    if cal is not None:
        machine.set_zero(cal)
    return p, machine


def encoders(p: Plant, machine: SimMachine) -> np.ndarray:
    """The shadow's encoder truth now (crank rad from pose 0, minus its zero error): what its STATUS.q would read."""
    return p.cranks()[0] - p.q0 - machine.zero
