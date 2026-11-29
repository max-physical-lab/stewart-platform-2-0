"""The crank-level engine on the emulated G474, across a turn boundary (the G-E1 check; engine.py, lastpose.py).

Normal motion: a leg ramped across a crank turn boundary reads back the theta it was commanded, within 0.05 deg (the G474 reports the
absolute angle, so nothing is folded). A whole-turn error the calibration did not set (`fault 0 turn 1`: the drive's count moves one
turn, the shaft does not): the continuity hold must fire, and the engine must not follow the jump (it stops, braked, and holds)."""

import os

import numpy as np
import pytest

from host import machsel
from host.crankrig.engine import Engine
from host.realsession import Session

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))


def _step(eng):
    """One loop iteration (what LegsLoop does under its lock): the status in, the host's angles out."""
    t = eng.clock.now()
    eng.m.send(eng.host_tick(t, eng.m.status()), t)


def theta_now(eng) -> float:
    return float(eng.theta(np.degrees(eng.m.status().q))[0])


def run_until(eng, s, cond, timeout=60.0) -> bool:
    end = s.clock.now() + timeout
    while s.clock.now() < end:
        _step(eng)
        if cond():
            return True
        s.clock.sleep(0.005)
    return False


@pytest.fixture
def booted():
    s = Session.open(machsel.parse("emu"), scale=SCALE, emu={"booted": True, "seed": 3}, link_timeout=0.4, continuity=True)
    yield s
    s.close()


def test_a_ramp_across_a_turn_boundary_reads_back_its_command(booted):
    s = booted
    eng = Engine(s, runs_dir="/tmp", machine="emu")  # (the loop is the test's: tick() by hand)
    assert run_until(eng, s, lambda: eng.c is not None)
    th0 = theta_now(eng)
    eng.start_ramp([0], th=th0 + 20.0, peak=7.0)  # crosses a boundary of the crank's residue (22.5 deg steps)
    assert run_until(eng, s, lambda: eng.ramp is None, 120.0)
    assert abs(theta_now(eng) - (th0 + 20.0)) < 0.05


def test_a_whole_turn_error_is_held_and_the_engine_does_not_follow(booted):
    s = booted
    eng = Engine(s, runs_dir="/tmp", machine="emu")
    assert run_until(eng, s, lambda: eng.c is not None)
    s.emulator.command("fault 0 turn 1")  # the drive's count is one whole turn off; the shaft does not move
    assert run_until(eng, s, lambda: s.machine.hold_enable is not None, 30.0)  # the continuity hold fired (lastpose.py)
    assert eng.c is None and eng.task.startswith(("stopped", "state"))  # braked: no commanded angle is followed after the jump
