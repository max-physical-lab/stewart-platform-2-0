"""#311 end to end on the emulated G474 (mujoco plant: its ESP and plate IMU, host/emu/espwire.py): an MCU reset reads leg 3 a whole turn
off, continuity holds Enable, calrun.zero.apply source imu (no truth given: the IMU's gravity chooses) puts the turn back; the zeros are then
unverified as every re-zero leaves them (Enable refused) until the zeros check clears them, and Enable runs."""

import math
from dataclasses import replace
from types import SimpleNamespace

import numpy as np
import pytest

from host.calrun import calwrites, rezero
from host.calrun.rezero import TURN
from host.served.realsession import Session
from host.session import hostframe, machsel
from tests.calfixtures import verify_zeros
from tests.emufix import powered


@pytest.fixture
def emu(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    s = Session.open(machsel.parse("emu"), scale=0.25, emu=powered({"seed": 3}), prepare=False, continuity=True)
    try:
        yield s
    finally:
        s.close()


def _read(s) -> np.ndarray:
    return s.machine.status().q + s.calib.zero_error


def test_a_leg_a_turn_off_after_an_mcu_reset_is_put_back_by_the_imu_and_enable_runs_once_verified(emu, monkeypatch):
    s = emu
    s.clock.sleep(5.0)
    truth = _read(s)
    rezero.rezero(s, truth, range(6))  # the reference (the reads as they are)
    verify_zeros(s)
    s.clock.sleep(0.3)
    s.calib = s.machine.calib = replace(s.calib, rev=s.calib.rev or 0)
    s.emulator.command("fault 3 turn -1")  # the CONFIG window's whole-turn error (the shaft stays)
    s.emulator.command("reboot 2")
    assert s.wait("off", 30.0)
    s.clock.sleep(0.3)
    assert abs(_read(s)[3] - (truth[3] - TURN)) < math.radians(0.05)
    with pytest.raises(ValueError, match="continuity leg 3 k=-1"):
        s.drive_power("enable")
    with monkeypatch.context() as m:  # (this fixture's drives are fed by another way than the switch the reset left off: `power motor on` else)
        m.setattr(s.machine, "motor_supply", lambda: None)
        assert s.report()["next"] == ["cal zero --source imu --legs 3"]  # #729: the doubted leg's re-zero, where `next` was empty
    assert hostframe.recal_legs(replace(s.calib, rev=None), s.keeper) is None  # (no file behind a session: every re-zero is refused)
    eng = SimpleNamespace(s=s, m=s.machine, zero=None, ramp_deg=None, log=lambda _m: None, lock=s.runner.lock)
    calwrites.zero_apply(eng, [3], None, None, source="imu")  # pyright: ignore[reportArgumentType] — a stand-in engine
    s.clock.sleep(0.3)
    assert np.abs(_read(s) - truth).max() < math.radians(0.05)  # the turn back, every leg as it was
    assert s.machine.zeros_unverified is not None  # (a re-zero's zeros wait for the check)
    with pytest.raises(ValueError, match="unverified"):
        s.drive_power("enable")
    verify_zeros(s)
    s.clock.sleep(0.3)
    assert s.keeper.held is None and s.machine.hold_enable is None
    s.drive_power("enable")
    assert s.wait("on", 10.0)
    s.drive_power("stop")
    assert s.wait("stopped", 10.0)
