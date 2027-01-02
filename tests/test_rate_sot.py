"""The two tick rates (hwc/motor/rate.py) against the places that must agree with them."""

import pytest

from hwc.motor.emu import board as emu_board
from hwc.motor.fwcfg import const
from hwc.motor.rate import FIRMWARE_HZ, HOST_HZ


def test_the_firmware_tick_is_the_firmware_rate() -> None:
    assert const("TICK") == pytest.approx(1 / FIRMWARE_HZ)  # fw_cfg.h FW_TICK, read through the one parser


def test_the_emulators_stream_is_the_host_rate() -> None:
    assert emu_board.STREAM == pytest.approx(1 / HOST_HZ)


def test_the_host_and_firmware_rates_are_equal_by_design() -> None:
    # one TARGET per host tick and one STATUS per firmware tick, one for one: changing one means changing the other
    assert HOST_HZ == FIRMWARE_HZ
