"""The emulator's `turn` fault (host/emu/drivelink.py) is a relabel of a drive's count, nothing that moves the leg (#680): reads and F5
targets are in one count, as on the drive. A relabel put on an enabled drive is gone at its next 0x92; one put on a drive that is off stays
(it stands for the G474 taking the wrong turn at boot). Fakes only."""

import math

import pytest

from host.emu.drivelink import Q, DriveLink

MOTOR_TURN = 2 * math.pi  # one turn of the count, motor rad


class Shaft:
    """The drive under the link: `at` its own count, `told` the last F5 target it got."""

    def __init__(self, enabled: bool):
        self.enabled, self.at, self.told = enabled, 100 / Q, None

    def read_pos(self) -> float:
        return self.at

    def f5(self, t, target, speed_rpm, acc) -> None:
        self.told = target

    def zero(self, t) -> None:
        self.at = 0.0


@pytest.mark.parametrize("enabled", [True, False])
def test_an_f5_to_where_it_reads_does_not_move_a_relabelled_drive(enabled):
    shaft = Shaft(enabled)
    link = DriveLink(0, [], shaft)
    link.turn(1)
    assert link.read_pos() == pytest.approx(shaft.at + MOTOR_TURN, abs=1 / Q)
    link.f5(0.0, link.read_pos(), 0, 0)
    assert shaft.told == pytest.approx(shaft.at, abs=1 / Q)


@pytest.mark.parametrize(("enabled", "left"), [(True, 0.0), (False, MOTOR_TURN)])
def test_a_0x92_takes_away_only_a_relabel_put_on_an_enabled_drive(enabled, left):
    link = DriveLink(0, [], Shaft(enabled))
    link.turn(1)
    link.zero(0.0)
    assert link.read_pos() == pytest.approx(left, abs=1 / Q)
