"""The crank-level engine on the emulated G474, across a turn boundary (the G-E1 check; engine.py, lastpose.py).

Normal motion: a leg ramped across a crank turn boundary reads back the theta it was commanded, within 0.05 deg (the G474 reports the
absolute angle, so nothing is folded). A leg's read that jumps a whole turn under drive: the drives are stopped and Enable is held until a
rezero (lastpose.trip_driven)."""

import os

import numpy as np
import pytest

from host.session import machsel
from host.calrun import rezero
from host.cranklevel.rigengine import Engine
from host.link.calmodel import TURN
from host.safety import continuity as c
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


def jump_one_status(turns) -> None:
    """The next STATUS the link's detector sees has leg 0 a whole turn on; the ones after agree with the reference again."""
    judge, step = turns.judge, [TURN]

    def jumped(qok, q, t):
        q = np.array(q, float)
        q[0] += step.pop() if step else 0.0
        return judge(qok, q, t)

    turns.judge = jumped


def test_a_whole_turn_jump_under_drive_stops_the_drives_and_holds_enable_until_a_rezero(booted):
    """#929: a leg's read jumps a whole turn while it is driven, then agrees with the reference again (the drive turns the shaft to hold its
    command), so nothing that looks at the angles later sees it: the jump itself holds Enable. The jump is fed to the link's detector: a turn
    put into the emulated drive's count is taken by the firmware's restart check instead when its reads are under 11.7 ms apart (fw_turn.c
    fw_restart_seen: the leg loses its angle), and which check sees it first is the machine's load."""
    s = booted
    eng = _enabled(s)
    assert run_until(eng, s, lambda: eng.c_deg is not None)
    assert s.wait("on", 10.0), (s.status().state, s.status().fault)
    before = s.machine.status().q.copy()
    jump_one_status(s.machine.link.turns)
    s.clock.sleep(1.0)
    assert s.keeper.held is not None and "continuity leg 0" in s.keeper.held, (s.keeper.held, s.status().state)
    assert s.keeper.doubted == (0,)
    assert s.wait(("stopped", "fault"), 10.0), (s.status().state, s.status().fault)  # the runner's guard stopped the drives
    s.drive_power("release", patience=10.0)  # the operator's way out (the verb: asked again while the platform settles)
    assert s.wait("off", 10.0), (s.status().state, s.status().fault)
    with pytest.raises(ValueError, match="continuity leg 0"):
        s.drive_power("enable")
    s.clock.sleep(0.3)
    last = c.read_last_pose(s.keeper.path, s.keeper.frame())
    assert last is not None and last.doubt == (0,)  # (marked in the file: the next session holds it too)
    rezero.rezero(s, before, range(6))  # the turn resolved (the operator's Confirm landing)
    verify_zeros(s)
    s.clock.sleep(0.3)
    cleared = c.read_last_pose(s.keeper.path, s.keeper.frame())
    assert s.keeper.held is None and cleared is not None and cleared.doubt == ()
