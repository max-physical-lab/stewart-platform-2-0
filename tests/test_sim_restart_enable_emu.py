"""#346: the SIM hub's Enable at a restart and on a brand-new state dir (host/served/realsession.py `opened`, boot_truth).

The SIM hub restarts on every deploy and its emulator boots at home, while the Keeper's reference file may hold an earlier run's reference.
A freshly booted simulated machine's reads are its truth, so its reference is them: the first Enable is allowed, and a brand-new state dir
needs no landing confirmation on SIM (REAL keeps both behaviours: tests/test_continuity_emu.py).

The stale reference is written directly with the Keeper's own writer (host/safety/continuity.py write_last_pose, in the Keeper's frame), so the
restart question is tested without driving the platform through the hub."""

import math
import time

import pytest

from host.served import sessionopen
from host.link.calmodel import TURN
from host.rules.opening import Opening
from host.safety import continuity as c
from host.session import machsel
from tests.emufix import SCALE, dark_start


def _open(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    return sessionopen.opened_session(machsel.parse("emu"), Opening(scale=SCALE, booted=False, powered=True))


def test_sim_restart_with_a_stale_whole_turn_reference_allows_the_first_enable(tmp_path, monkeypatch):
    s = _open(tmp_path, monkeypatch)
    try:
        s.clock.sleep(5.0)
        assert s.keeper is not None
        path, frame = s.keeper.path, s.keeper.frame()
        reads = s.machine.status().q.copy()  # where the platform stands now (cold, on its blocks)
    finally:
        s.close()
    # an earlier run's last stop: leg 0 a whole turn away from where the restarted emulator boots (the case the Keeper holds on REAL)
    stale = reads.copy()
    stale[0] += TURN
    c.write_last_pose(path, [float(x) for x in stale], frame, 10**6, time.time())
    assert c.read_last_pose(path, frame) is not None

    s2 = _open(tmp_path, monkeypatch)  # a fresh emulator, booted cold again, on the same state dir
    try:
        assert s2.keeper is not None and s2.keeper.path == path
        assert s2.keeper.held is None, (
            s2.keeper.held
        )  # the boot reads are the truth: the stale file does not hold the SIM
        s2.clock.sleep(5.0)
        s2.drive_power("enable")  # the first Enable after the restart: allowed
        assert s2.wait("on", 30.0)
    finally:
        s2.close()


def test_brand_new_state_dir_allows_the_first_enable_without_a_landing(tmp_path, monkeypatch):
    s = _open(tmp_path, monkeypatch)
    try:
        assert (
            tmp_path / "state" / "last_pose.emu.json"
        ).exists()  # the reference is seeded from the boot reads at open, no file needed
        assert s.keeper is not None and s.keeper.held is None, s.keeper and s.keeper.held
        s.clock.sleep(5.0)
        s.drive_power("enable")
        assert s.wait("on", 30.0)
    finally:
        s.close()


def _leg_4_moved(q):
    q[4] -= math.radians(
        10.0
    )  # #684: the last emulator stopped with leg 4 elsewhere (the move an agent made before `sim reset`)
    return q


def _two_turns_on_every_leg(q):
    return (
        q + 2 * TURN
    )  # #627: within the G474's gate on every leg, so the new plant's reads were silently labelled two turns (pose 77 mm) up


@pytest.mark.parametrize("left", [_leg_4_moved, _two_turns_on_every_leg])
def test_a_new_dark_emulator_is_not_judged_against_the_last_ones_legs(tmp_path, monkeypatch, left):
    """sim.reset and a hub restart open a new emulator, the motor supply off. The boot CONFIG named the last emulator's legs as its reference:
    a moved leg was refused as ambiguous once the supply came on (only a camera could pick), a whole number of turns was believed."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    fed = sessionopen.opened_session(machsel.parse("emu"), Opening(scale=SCALE, powered=True))
    try:
        fed.clock.sleep(5.0)
        assert fed.keeper is not None
        path, frame, reads = fed.keeper.path, fed.keeper.frame(), fed.machine.status().q.copy()  # (cold, on its blocks)
    finally:
        fed.close()
    c.write_last_pose(path, [float(x) for x in left(reads.copy())], frame, 10**6, time.time())

    with dark_start():
        dark = sessionopen.opened_session(machsel.parse("emu"), Opening(scale=SCALE))
    try:
        dark.clock.sleep(5.0)
        dark.machine.motor_power(1)
        deadline = time.monotonic() + 90.0
        while (
            not dark.power_step()
        ):  # (the hub's Powerup companion's look: a waiting session opens its drives by these)
            assert time.monotonic() < deadline, dark.waiting
            time.sleep(0.5)
        dark.clock.sleep(5.0)
        assert dark.machine.status().q == pytest.approx(reads, abs=math.radians(1.0))
        assert dark.keeper is not None and dark.keeper.held is None, dark.keeper and dark.keeper.held
        dark.drive_power("enable")
        assert dark.wait("on", 30.0), dark.status().fault
    finally:
        dark.close()
