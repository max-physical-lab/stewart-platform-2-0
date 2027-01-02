"""The CAN buses (hwc/motor/emu/can.py) and the clocked drive (hwc/motor/emu/drive.py):
wire time, one bus at a time, one frame per drive tick, the F5 delay."""

import numpy as np
import pytest

from hwc.motor.emu.can import Bus, frame_bits, frame_time, min_frame_time
from hwc.motor.emu.drive import BENCH_SERVE, REPLY_PROC, RX_DEPTH, DRIVE_TICK, WRITE, Drive
from tests.built import servo

F5 = bytes(
    [0xF5, 0x03, 0xE8, 0x00, 0x00, 0x40, 0x00, 0x44]
)  # an F5 frame's data: 7 bytes and the SERVO42D checksum (id 1)
F5_TX = frame_time(1, F5)  # the same count the G474's receive path takes (tests/test_g474c_canbits.py): 122 bits


def test_frames_take_their_exact_bits_and_wait_for_their_own_bus():
    assert frame_bits(1, F5) == 122  # the C count on this frame: 122 (stuff bits included)
    assert frame_bits(1, bytes([0x31, 0x32])) == 66  # a read request: 2 bytes
    assert min_frame_time(8) == pytest.approx(111 / 500e3)  # 47 + 8n unstuffed: the least a frame of 8 bytes takes
    b, got = Bus((0, 1)), []
    for leg in (0, 1):
        b.send(0.0, 1, F5, lambda t, leg=leg: got.append((leg, t)))
    b.step(1.0)
    assert got == [(0, pytest.approx(F5_TX)), (1, pytest.approx(2 * F5_TX))]  # the pair's second 0.244 ms later


def test_the_wire_takes_the_frame_it_carries():
    zeros, ones = frame_time(1, bytes(8)), frame_time(1, b"\xff" * 8)
    assert frame_time(1, bytes(8)) == pytest.approx(
        128 / 500e3
    )  # all-zero data stuffs every fifth bit: the C count, 128
    assert zeros != ones


def _drive(phase=0.0):
    P, _ = servo()
    d = Drive(P, abs0=0.0, clock=(DRIVE_TICK, phase))
    d.enabled = True
    return d


def _run(d, t0, t1, dt=1e-5):
    for t in np.arange(t0, t1, dt):
        d.step(float(t), 0.0, 0.0)


def test_an_f5_acts_one_tick_of_phase_after_the_fits_delay_less_the_benchs_phase():
    delays = []
    for phase in np.linspace(0, DRIVE_TICK, 40, endpoint=False):
        d = _drive(phase)
        d.f5(0.0, 1.0, 1000, 0)  # arrives at 0
        t = 0.0
        while d.servo.target != 1.0 and t < 5e-3:  # the reference starts once the F5 acts
            d.step(t, 0.0, 0.0)
            t += 1e-5
        delays.append(t)
    delays = np.array(delays) + F5_TX  # from the send: on the wire first
    assert delays.min() == pytest.approx(d.td - BENCH_SERVE + F5_TX, abs=2e-5)  # the arrival on a tick
    assert delays.max() - delays.min() == pytest.approx(DRIVE_TICK, abs=5e-5)  # the tick's phase: one tick of spread


def test_one_frame_per_tick_reads_included():
    d = _drive(0.5e-3)
    served = []
    d.request(0.0, served.append)
    d.request(0.0, served.append)
    d.request(0.0, served.append)
    _run(d, 0.0, 4e-3)
    assert served == pytest.approx(
        [0.5e-3 + k * DRIVE_TICK + REPLY_PROC for k in range(3)]
    )  # each served on a tick, its reply out after
    assert d.heard == 0.0  # 0x98 fed when they arrived


def test_a_flood_fills_the_rx_fifo_and_the_newest_frames_are_lost():
    d = _drive(0.5e-3)
    served = []
    for k in range(10):  # ten requests in before its first tick (a burst the drive cannot keep up with)
        d.request(0.0 if k < RX_DEPTH else 1e-4, lambda ts, k=k: served.append(k))
    assert d.heard == 0.0  # the lost ones feed no 0x98: the drive never saw them
    _run(d, 0.0, 12e-3)
    assert served == list(range(RX_DEPTH)) and d.dropped == 10 - RX_DEPTH  # the first six, in order
    d.request(12e-3, lambda ts: served.append("after"))  # drained: heard again
    _run(d, 12e-3, 14e-3)
    assert served[-1] == "after" and d.dropped == 10 - RX_DEPTH


def test_nothing_is_served_while_deaf_after_0x3d_and_then_in_order():
    d = _drive()
    d.tripped = True
    d.clear(0.0)
    _run(d, 0.0, 2e-3)
    served = []
    d.request(0.25, served.append)
    _run(d, 2e-3, 0.32, dt=1e-4)
    assert served and served[0] >= 0.315 - 1e-9  # held to the end of the deaf window (0.215–0.315 s)


def test_a_0x9d_write_replies_about_5_4_ms_after_it_is_sent_and_holds_the_frames_behind_it():
    d = _drive(0.5e-3)
    replied, served = [], []
    d.set_stall(0.0, 0.4, 0.2, replied.append)  # served at the 0.5 ms tick
    d.request(0.0, served.append)
    _run(d, 0.0, 8e-3)
    assert replied == pytest.approx([0.5e-3 + WRITE]) and d.stall_config() == (0.4, 0.2)
    assert abs(replied[0] - 5.4e-3) < DRIVE_TICK  # from its send (0, here on the wire at once): ~5.4 ms
    assert served and served[0] >= 0.5e-3 + WRITE - 1e-9  # deaf while it writes, the request queued
    d.set_silence(8e-3, 0.3, replied.append)  # 0x98: no flash, replied when served
    _run(d, 8e-3, 10e-3)
    assert d.silence == 0.3 and replied[1] - 8e-3 <= DRIVE_TICK
