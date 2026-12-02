"""host/link/linkio.py Clock: one link time for the host and the emulator through a shared file (`path`), a scale change that never jumps link
time, and a pause (scale 0) that stops it and that a sleeper waits out. The SIM's pause and rate (sim.pause, sim.timescale) on the emulated
machine set it; the emulator's process reads it (host/emu/emulator.py --clock)."""

import threading
import time

import pytest

from host.link.linkio import PAUSED_POLL, Clock, shared_clock


def test_a_second_clock_on_the_file_reads_the_firsts_link_time():
    path = shared_clock()
    a = Clock(2.0, path)
    b = Clock(1.0, path)  # (joins a's: its own scale is not used)
    assert b.scale == 2.0
    time.sleep(0.02)
    assert abs(a.now() - b.now()) < 1e-3


def test_a_scale_change_goes_on_from_where_link_time_is_and_zero_stops_it():
    path = shared_clock()
    a, b = Clock(1.0, path), Clock(1.0, path)
    time.sleep(0.02)
    before = b.now()
    a.set_scale(0.0)
    held = b.now()
    assert held >= before and held - before < 5e-3  # no jump
    time.sleep(0.03)
    assert b.now() == held and b.wall(1.0) == PAUSED_POLL  # (a waiter looks again that often: a resume is seen)
    a.set_scale(1.0)
    time.sleep(0.03)
    assert 0.025 < b.now() - held < 0.06


def test_a_sleeper_waits_a_pause_out():
    a = Clock(1.0, shared_clock())
    a.set_scale(0.0)
    threading.Timer(0.08, lambda: a.set_scale(1.0)).start()
    t0 = time.monotonic()
    a.sleep(0.01)
    assert 0.085 < time.monotonic() - t0 < 500 * PAUSED_POLL  # waited the 80 ms pause; the upper is a hang guard (500 polls)


def test_a_negative_scale_is_refused():
    with pytest.raises(ValueError):
        Clock(1.0).set_scale(-1.0)
