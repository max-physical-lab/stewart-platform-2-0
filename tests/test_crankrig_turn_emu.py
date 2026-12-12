"""The crank-level engine on the emulated G474, across a turn boundary (the G-E1 check; engine.py, lastpose.py).

Normal motion: a leg ramped across a crank turn boundary reads back the theta it was commanded, within 0.05 deg (the G474 reports the
absolute angle, so nothing is folded). A whole-turn error the calibration did not set (`fault 0 turn 1`: the drive's count moves one
turn, the shaft does not): the engine must not follow the jump (it stops, braked), and the next Enable is held (lastpose.check)."""

import os

import numpy as np
import pytest

from host.session import machsel
from host.calrun import rezero
from host.cranklevel.rigengine import Engine
from host.served.realsession import Session
from tests.calfixtures import verify_zeros
from tests.emufix import powered

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))


def _step(eng):
    """One loop iteration (what the runner does at its tick): the status in, the host's angles out."""
    t = eng.clock.now()
    eng.m.send(eng.tick(t, eng.m.status()), t)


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


def _enabled(s) -> Engine:
    """The engine on the booted emu, Enabled (the continuity hold lifts once the fixture seeded the reference); the loop is the test's."""
    eng = Engine(s, runs_dir="/tmp", machine="emu")
    if s.machine.status().state != "on":
        eng.begin_enable()
    return eng


@pytest.fixture
def booted(tmp_path, monkeypatch):
    # its own state tree: the rezero below writes the calibration (and its journal), and a shared one (design/out, or another worker's)
    # held a pending rezero from another run ('reconcile or discard it first') or a calibration not this emulator's
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path))
    s = Session.open(machsel.parse("emu"), scale=SCALE, emu=powered({"booted": True, "seed": 3}), continuity=True)
    s.clock.sleep(5.0)
    # braked at connect (stopped) before the rezero; a loaded box can lose the emulated link for a moment (fault until the reconnect: 12-01,
    # the whole suite on felix found it in fault at 5 s), so the wait rides through a reconnect rather than reading the state once
    assert s.wait(("stopped", "off"), 60.0), s.machine.status()
    rezero.rezero(s, s.machine.status().q.copy(), range(6))  # the reference where the legs stand (the operator's Confirm landing)
    verify_zeros(s)
    s.clock.sleep(0.3)
    yield s
    s.close()


def test_a_ramp_across_a_turn_boundary_reads_back_its_command(booted):
    s = booted
    eng = _enabled(s)
    assert run_until(eng, s, lambda: eng.c_deg is not None)
    th0 = theta_now(eng)
    eng.start_move([0], th=th0 + 20.0, speed=7.0 / 15, epoch=0)  # crosses a boundary of the crank's residue (22.5 deg steps)
    assert run_until(eng, s, lambda: eng.ramp_deg is None, 120.0)
    assert abs(theta_now(eng) - (th0 + 20.0)) < 0.05


def test_a_whole_turn_error_is_held_and_the_engine_does_not_follow(booted):
    s = booted
    eng = _enabled(s)
    assert run_until(eng, s, lambda: eng.c_deg is not None)
    s.emulator.command("fault 0 turn 1")  # the drive's count is one whole turn off; the shaft does not move
    assert run_until(eng, s, lambda: eng.c_deg is None, 30.0)  # the read is a turn from the command: the engine stops, it never follows the jump
    assert eng.task.startswith(("stopped", "state"))  # braked
    # two designed catchers race for the same jump (22.5 deg in a read interval): the host's engine (the read a turn from the command: a
    # stop, then lastpose's continuity hold at the next Enable) and the G474's restart check (R38, fw_turn.c: a 0x31 that jumped faster than
    # the crank can is a drive that restarted: its angle forgotten, qok 0, a fault). Which one sees it first is the read interval's (8 ms:
    # R38; longer: the engine). Either way the engine never followed and the next Enable is refused for leg 0.
    assert s.release_retry()  # the operator's way out (over a forgotten leg the G474 wants the Release twice: release_retry asks again)
    assert s.wait("off", 10.0), (s.status().state, s.status().fault)  # (release_retry is content with a fault; the drives must be off)
    with pytest.raises(ValueError, match=r"continuity leg 0|legs \[0\] have no") as held:
        s.drive_power("enable")
    if "continuity" in str(held.value):
        assert s.machine.hold_enable is not None
