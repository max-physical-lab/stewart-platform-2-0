"""The emulator's `turn` fault (hwc/motor/emu/drivelink.py) is a relabel of a drive's count, nothing that moves the leg (#680): reads and F5
targets are in one count, as on the drive. A relabel put on an enabled drive is gone at its next 0x92; one put on a drive that is off stays
past the 0x92s it gets while off (it stands for the G474 taking the wrong turn at boot) and is gone at the first one it gets enabled. And its
`one_phase` counts enables, not F3 1 frames (#341). Fakes only."""

import math

import pytest

from hwc.motor.emu.drivelink import Q, DriveLink

MOTOR_TURN = 2 * math.pi  # one turn of the count, motor rad


class Shaft:
    """The drive under the link: `at` its own count, `told` the last F5 target it got."""

    def __init__(self, enabled: bool):
        self.enabled, self.at, self.told = enabled, 100 / Q, None
        self.theta, self.phase_next = 0.0, None

    def read_pos(self) -> float:
        return self.at

    def f5(self, t, target, speed_rpm, acc) -> None:
        self.told = target

    def zero(self, t) -> None:
        self.at = 0.0

    def f3(self, t, on) -> None:
        self.enabled = on
        if on:
            self.phase_next = None  # (the drive's enable takes it)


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


def test_enable_after_a_relabel_on_an_off_drive_holds_the_shaft_where_it_is():
    """#910: Enable sends each drive 0x92 and then F5 0 ("hold here"). The relabel stayed, so the F5 turned the shaft a whole turn, and a Stop
    that landed in the move faulted the machine as a restarted drive."""
    shaft = Shaft(enabled=False)
    link = DriveLink(0, [], shaft)
    link.turn(-1)
    link.zero(0.0)  # the boot's origin: the drive is off, the relabel is still read
    assert link.read_pos() == pytest.approx(-MOTOR_TURN, abs=1 / Q)
    shaft.enabled = True  # F3 1
    link.zero(0.0)
    link.f5(0.0, 0.0, 0, 0)
    assert shaft.told == pytest.approx(shaft.at, abs=1 / Q)
    assert link.read_pos() == pytest.approx(0.0, abs=1 / Q)


def test_an_f3_1_asked_again_uses_up_no_further_one_phase_enable():
    """The board asks an F3 1 again when its answer is late: the drive is on already, and its next enable is the one after an F3 0."""
    link = DriveLink(0, [], Shaft(enabled=False))
    link.one_phase = 2
    link.f3(0.0, True)
    link.f3(0.1, True)
    assert link.one_phase == 1
    link.f3(0.2, False)
    link.f3(0.3, True)
    assert link.one_phase == 0
