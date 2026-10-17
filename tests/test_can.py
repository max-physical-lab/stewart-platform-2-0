"""The CAN buses (balance/can.py) and the clocked drive (balance/drive.py):
wire time, one bus at a time, one frame per drive tick, the F5 delay."""

import numpy as np
import pytest

from balance.can import F5_TX, Bus, frame_time
from balance.drive import F5_TX as DRIVE_F5_TX
from balance.drive import TICK, Drive
from balance.servo import load

P, _ = load()


def test_frames_take_their_bits_and_wait_for_their_own_bus():
    assert frame_time(8) == pytest.approx(0.244e-3, abs=1e-6) and frame_time(2) == pytest.approx(0.139e-3, abs=1e-6)
    assert DRIVE_F5_TX == pytest.approx(F5_TX, abs=1e-6)  # the drive's dead time is split off this
    b, got = Bus((0, 1)), []
    for leg in (0, 1):
        b.send(0.0, 8, lambda t, leg=leg: got.append((leg, t)))
    b.step(1.0)
    assert got == [(0, pytest.approx(F5_TX)), (1, pytest.approx(2 * F5_TX))]  # the pair's second 0.24 ms later


def _drive(phase=0.0):
    d = Drive(P, abs0=0.0, clock=(TICK, phase))
    d.enabled = True
    return d


def _run(d, t0, t1, dt=1e-5):
    for t in np.arange(t0, t1, dt):
        d.step(float(t), 0.0, 0.0)


def test_an_f5_starts_dead_after_the_tick_that_serves_it_mean_td():
    delays = []
    for phase in np.linspace(0, TICK, 40, endpoint=False):
        d = _drive(phase)
        d.f5(0.0, 1.0, 1000, 0)  # arrives at 0
        t = 0.0
        while d.servo.target != 1.0 and t < 5e-3:  # the reference starts once the F5 acts
            d.step(t, 0.0, 0.0)
            t += 1e-5
        delays.append(t)
    delays = np.array(delays) + F5_TX  # from the send: on the wire first
    assert delays.mean() == pytest.approx(P["td"], abs=2e-5)
    assert delays.max() - delays.min() == pytest.approx(TICK, abs=5e-5)  # the tick's phase: one tick of spread


def test_one_frame_per_tick_reads_included():
    d = _drive(0.5e-3)
    served = []
    d.request(0.0, served.append)
    d.request(0.0, served.append)
    d.request(0.0, served.append)
    _run(d, 0.0, 4e-3)
    assert served == pytest.approx([0.5e-3, 0.5e-3 + TICK, 0.5e-3 + 2 * TICK])
    assert d.heard == 0.0  # 0x98 fed when they arrived


def test_nothing_is_served_while_deaf_after_0x3d_and_then_in_order():
    d = _drive()
    d.tripped = True
    d.clear(0.0)
    _run(d, 0.0, 2e-3)
    served = []
    d.request(0.25, served.append)
    _run(d, 2e-3, 0.32, dt=1e-4)
    assert served and served[0] >= 0.315 - 1e-9  # held to the end of the deaf window (0.215–0.315 s)
