"""A stopped emulator (SIGSTOP on its process, the real machine's link unchanged): a short stop is latency, not a loss; a stop past EMU_HANG
loses the link, and the hub reconnects once the emulator runs again. Meanwhile the link clock holds the hub's time (host/base/clock.py Clock)
so the host's budgets are not spent by the emulator's pace. Link seconds on the hub and the emulator's wall seconds are both the test's."""

import os
import signal
import time

import pytest

from host.base.clock import EMU_HANG
from tests.emufix import booted_session
from tests.realws import enable_at_rest


@pytest.fixture
def booted():
    s = booted_session()
    yield s
    s.close()


def _enabled(s) -> None:
    enable_at_rest(s)
    assert s.wait("on", 30), s.status()


def test_a_short_stop_of_the_emulator_is_latency_not_a_loss(booted):
    s = booted
    _enabled(s)
    pid = s.emulator.proc.pid
    for seconds in (0.5, 2.0):  # wall s: both under EMU_HANG
        os.kill(pid, signal.SIGSTOP)
        time.sleep(seconds)
        os.kill(pid, signal.SIGCONT)
        s.clock.sleep(1.0)  # link s: the emulator catches up, the link time moves on again
    lost = [(e["t"], e.get("why")) for e in s.machine.log.events("lost")]
    assert s.machine.stats["losses"] == 0 and s.status().fault is None and s.status().state == "on", lost
    s.drive_power("stop")  # the emulator takes the host's commands again
    assert s.wait("stopped", 30), s.status()


def test_a_stop_past_emu_hang_loses_the_link_within_a_bound_and_the_hub_reconnects(booted):
    s = booted
    _enabled(s)
    pid = s.emulator.proc.pid
    t0 = time.monotonic()
    os.kill(pid, signal.SIGSTOP)
    try:
        end = t0 + EMU_HANG + 20
        while s.machine.stats["losses"] == 0 and time.monotonic() < end:
            time.sleep(0.05)
        lost_after = time.monotonic() - t0
    finally:
        os.kill(pid, signal.SIGCONT)
    loaded = time.monotonic()
    while time.monotonic() - loaded < 4.0:  # a loaded machine from here on: the emulator runs a twentieth of the time
        os.kill(pid, signal.SIGSTOP)
        time.sleep(0.095)
        os.kill(pid, signal.SIGCONT)
        time.sleep(0.005)
    # caught up with the link at least once since: the stop's time is not simulated, repaid at this pace it never would be (#930)
    assert s.clock.world_behind() < time.monotonic() - loaded
    assert s.machine.stats["losses"] >= 1, s.status()
    # the last world publish was just before the stop: the loss comes EMU_HANG of wall time after it, the watch's own tick on top
    assert EMU_HANG - 1.0 <= lost_after <= EMU_HANG + 3.0, lost_after
    assert s.wait("stopped", 60), s.status()  # the stop the loss wrote reaches the emulator once it runs again
    assert s.status().fault is None and s.machine.stats["reconnects"] >= 1
