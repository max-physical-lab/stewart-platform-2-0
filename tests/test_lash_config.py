"""#308: the CONFIG's homing turns are the turn of the single-turn read the encoders give at boot, backlash included.

Leg 2's magnet puts home within the backlash offset of the single-turn wrap: at pose 0 the crank is 0, so the read sits on the wrap's
near side only once the encoder reads the crank less the drive's 0.6° offset (1.2° backlash). A count taken before the offset exists
(the build-time count, when the plant has not run) takes the other turn: the firmware would pick it, and the walk would fly on.
"""

from __future__ import annotations

import numpy as np

from evals.perturb import Perturb, plant_kwargs
from host.base.machines import RATIO
from hwc.motor.emu.board import homing_turns
from host.emu.cmachine import CMachine
from hw.ball import BALLS
from plant.plant import Plant

LEG = 2
ABS0 = (
    0.05  # rad: leg 2's magnet: the read at pose 0 is +0.05 rad; the 0.6° offset (0.17 rad of motor) takes it below 0
)


def _plant() -> Plant:
    p = Plant(BALLS["golf"], **plant_kwargs(Perturb(lash=1.2)))
    for i, dv in enumerate(p.drives):
        dv.abs0 = ABS0 if i == LEG else 1.0
    return p


def test_config_turns_are_the_boot_read_with_backlash():
    p = _plant()
    abs0 = np.array([dv.abs0 for dv in p.drives])
    no_offset = int(
        homing_turns(abs0, p.cranks()[0] - p.q0, RATIO)[LEG]
    )  # the read before any offset: what a count taken at build sees
    truth = (
        _plant()
    )  # the boot's read, on a plant of its own (the machine's plant below is not stepped or synced by the test)
    truth.sync_backlash()
    expected = int(homing_turns(abs0, truth.cranks()[0] - truth.q0 - truth.off, RATIO)[LEG])
    assert no_offset != expected  # the magnet is on the edge: the offset is what picks the turn
    m = CMachine(plant=p, booted=False)
    assert m.calib.turns[LEG] == expected
