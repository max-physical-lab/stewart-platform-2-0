"""The emulator's stamps under load (host/emu/emulator.py `stamp`): a burst of TARGETs read late is applied at the times it was written,
never later than it was read. The host's deaf check has no daemon counterpart yet: #1561."""

import math
from typing import Any
from types import SimpleNamespace

import numpy as np

from hwc.motor import wire
from host.emu.emulator import Emulator
from hwc.motor.emu.emulator import USB_ONE_WAY
from host.base.machines import STEWART


def emulator(base=10.0, c0=2.0, world_t=math.inf) -> Any:
    e: Any = object.__new__(Emulator)
    e.clock, e.base, e.c0, e._rx_last = SimpleNamespace(path="/shared"), base, c0, -math.inf
    e.board = SimpleNamespace(
        world=SimpleNamespace(m=SimpleNamespace(n=6), p=SimpleNamespace(t=world_t))
    )  # (the world's now, plant s: ahead of every read by default)
    return e


def target(tag):
    return wire.encode(wire.Target(tag, np.zeros(6)), STEWART)[:-1]  # (the COBS body: the bytes before its 0x00)


def test_a_target_read_late_is_stamped_when_it_was_written():
    e = emulator()
    # written at link 2.000, 2.00125, 2.0025; the held process read all three at plant 10.150
    ats = [e.stamp(target(2.0 + k * 0.00125), got=10.150) for k in range(3)]
    np.testing.assert_allclose(ats, [10.0 + k * 0.00125 + USB_ONE_WAY for k in range(3)], atol=2e-6)


def test_a_stamp_is_never_later_than_the_read_nor_before_the_last():
    e = emulator()
    assert e.stamp(target(2.5), got=10.2) == 10.2  # (a tag ahead of the read: the read bounds it)
    assert e.stamp(target(2.0), got=10.3) == 10.2  # (never before the last packet's)
    assert e.stamp(b"\x01\x02", got=10.4) == 10.4  # (not a TARGET: when it was read)


def test_an_aux_read_by_a_world_behind_the_line_does_not_hold_back_the_targets_after_it():
    """#376: an `esp` command (AUX) read at plant 11.000 while the world was at 10.991 was stamped 11.000; the inbox is applied in order, so
    the TARGETs due after it waited for the world to reach 11.000, their count stood and the host read a deaf G474 (SIM 3/10 sends, 12-05).
    Stamped at the world's now, the TARGETs keep their own times."""
    e = emulator(world_t=10.991)
    aux = wire.encode(wire.AuxCmd(1, "imu id"), STEWART)[:-1]
    ats = [
        e.stamp(target(2.990), got=11.0),
        e.stamp(aux, got=11.0),
        e.stamp(target(2.995), got=11.0),
        e.stamp(target(2.999), got=11.0),
    ]
    np.testing.assert_allclose(
        ats, [10.990 + USB_ONE_WAY, 10.991, 10.995 + USB_ONE_WAY, 10.999 + USB_ONE_WAY], atol=2e-6
    )


def test_without_a_shared_clock_the_read_is_the_stamp():
    e = emulator()
    e.clock = SimpleNamespace(path=None)
    assert e.stamp(target(2.0), got=10.15) == 10.15
