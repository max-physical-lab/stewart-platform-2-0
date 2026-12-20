"""The AUX stream is fresh only after a complete IMU sample is received."""

from types import SimpleNamespace

import pytest

from host.machine import espaux
from host.link.wire import AuxLine
from tests.livestub import resting_machine
from tests.manualclock import ManualClock


class Meter:
    def __init__(self):
        self.samples = []

    def reset(self, *args):
        pass

    def local(self, *args):
        return float("nan")

    def heard(self, *args, **kwargs):
        self.samples.append((args, kwargs))


def source():
    clock = ManualClock(10.0)
    meter = Meter()
    heard = espaux.Heard(meter)
    machine = resting_machine(link=SimpleNamespace(on_aux=heard, clock=clock))
    return clock, meter, heard, machine


def emit(heard, at, text):
    heard(at, AuxLine(0, text), 0)


@pytest.mark.parametrize("line", ["imu 1 2 3 4 5 6 7 broken!", "imu 1 2 nope 4 5 6 7 0000100"])
def test_malformed_sample_does_not_refresh_or_consume_a_single_read(line):
    clock, meter, heard, machine = source()
    heard.asked = 1
    emit(heard, 10.0, line)
    assert heard.asked == 1
    assert not espaux.streaming(machine)
    assert not meter.samples
    emit(heard, 10.1, "imu 1 2 3 4 5 6 7 0000100")
    assert heard.asked == 0
    assert not espaux.streaming(machine)
    assert len(meter.samples) == 1
    clock.t = 10.2
    emit(heard, clock.t, "imu 1 2 3 4 5 6 7 0000200")
    assert espaux.flowing(machine)


def test_invalid_line_cannot_revive_a_stopped_stream():
    clock, _, heard, machine = source()
    emit(heard, 10.0, "imu 1 2 3 4 5 6 7 0000100")
    emit(heard, 10.1, "ok imu rate=0")
    clock.t = 10.5
    emit(heard, clock.t, "imu 1 2 bad 4 5 6 7 0000200")
    assert heard.stopped()
    assert not espaux.streaming(machine)


def test_valid_samples_are_accepted_across_clock_wrap_and_reboot():
    clock, meter, heard, machine = source()
    for at, text in (
        (10.0, "imu 1 2 3 4 5 6 7 9999999"),
        (10.01, "imu 1 2 3 4 5 6 7 0000001"),
        (10.02, "boot"),
        (10.03, "imu 1 2 3 4 5 6 7 0000000"),
    ):
        clock.t = at
        emit(heard, at, text)
    assert len(meter.samples) == 3
    assert heard.imu_at == 10.03
    assert espaux.flowing(machine)


def test_a_valid_averaged_sample_can_follow_a_later_stamped_single_read():
    clock, _, heard, machine = source()
    heard.asked = 1
    emit(heard, 10.0, "imu 1 2 3 4 5 6 7 0100000")
    clock.t = 10.01
    emit(heard, clock.t, "imu 1 2 3 4 5 6 7 0099900")
    assert espaux.flowing(machine)
