"""The emulator's homing turn count agrees with the 14-bit single-turn reading the firmware makes (#835). A shaft within half a count of a turn
boundary reads 0 on the axis, so its turn count is 0; the unquantized fraction put it a whole crank turn (22.5 deg) off."""

import math

import numpy as np
import pytest

from hwc.motor.emu.board import homing_turns, zero_error
from hwc.motor.emu.drivelink import Q, DriveLink, abs_qz
from host.link.calmodel import TURN
from host.base.machines import RATIO

# motor rad with abs0 = 0 (the shaft's angle is RATIO * land), and the turn count the firmware's reading implies
BOUNDARY = [
    (-0.4 / Q, 0),  # rounds up to count 16384 = 0: reads 0 on turn 0 (the unquantized fraction gave -1)
    (+0.6 / Q, 0),  # rounds to count 1
    (-0.6 / Q, -1),  # rounds to count 16383: the reading is just below a turn, so the shaft is one turn back of 0
]
HALF_COUNT = 0.5 / (Q * RATIO)  # crank rad: half a count of the 14-bit reading


def _firmware_crank(abs0, land, k):
    """The crank the firmware's view reconstructs from the turns and its 14-bit reading (rad)."""
    return k * TURN + abs_qz((RATIO * land + abs0) % (2 * math.pi)) / RATIO


@pytest.mark.parametrize(("motor", "turns"), BOUNDARY)
def test_the_turn_count_matches_the_firmware_reading_at_a_count_boundary(motor, turns):
    abs0 = np.zeros(6)
    land = np.zeros(6)
    land[0] = motor / RATIO  # (abs0 0: the motor angle is RATIO * land)
    k = homing_turns(abs0, land, RATIO)
    assert k[0] == turns
    assert abs(_firmware_crank(abs0[0], land[0], k[0]) - (land[0] + zero_error(abs0, RATIO)[0])) < HALF_COUNT


def test_the_reconstruction_holds_within_half_a_count_on_both_sides_of_every_boundary():
    rng = np.random.default_rng(835)
    abs0 = rng.uniform(0, 2 * math.pi, 6)
    for d in np.linspace(-3, 3, 61) / Q:  # motor rad: up to three counts either side of a turn boundary
        land = (2 * math.pi * rng.integers(-2, 3, 6) - abs0 + d) / RATIO
        k = homing_turns(abs0, land, RATIO)
        read = abs_qz((RATIO * land + abs0) % (2 * math.pi)) / RATIO
        err = np.abs(k * TURN + read - (land + zero_error(abs0, RATIO)))
        assert np.all(err <= HALF_COUNT * (1 + 1e-9)), (d * Q, err.max() / HALF_COUNT)


def test_the_drive_link_reads_the_same_count_the_homing_uses():
    class Drive:
        def __init__(self, x):
            self.x = x

        def read_abs(self):
            return self.x

    for x in (2 * math.pi - 0.4 / Q, 0.6 / Q, 1.234):
        assert DriveLink(0, [], Drive(x)).read_abs() == float(abs_qz(x))
