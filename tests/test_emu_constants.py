"""The emulator reads the host's and the models' numbers, not copies: the gearbox ratio (host/emu/board.py) and the CAN bit rate's
default (host/emu/applib.py bittime, read from hwc/motor/emu/can.py at call time)."""

import numpy as np

from hwc.motor.emu import can
from host.emu import applib as A
from host.emu import board


class _Stop(Exception):
    pass


def test_the_crude_plants_start_cranks_scale_with_the_ratio(monkeypatch):
    got = []

    def capture(abs0, clocks, theta, log):
        got.append(np.asarray(theta))
        raise _Stop

    monkeypatch.setattr(board, "CrudePlant", capture)
    monkeypatch.setattr(board, "RATIO", 8)
    try:
        board.build(seed=0, plant="crude")
    except _Stop:
        pass
    # the motor-side start lies within -0.9..0.5 crank turns of the ratio, so with the ratio at 8 it is bounded by 8
    assert got and np.all(got[0] >= -0.9 * 8) and np.all(got[0] <= 0.5 * 8)


def test_bittime_defaults_to_the_cans_bit_rate(monkeypatch):
    monkeypatch.setattr(can, "CAN_BIT_RATE", 250e3)

    def fields(bt):
        return None if bt is None else (bt.presc, bt.seg1, bt.seg2, bt.sjw, bt.tq, bt.sample)

    got, want = A.bittime(40_000_000), A.bittime(40_000_000, 250_000)
    assert want is not None and fields(got) == fields(want)  # (BitTime is a ctypes struct: compare its fields)
