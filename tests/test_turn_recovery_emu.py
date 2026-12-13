"""#929's recovery end to end on the emulated G474 with its plate IMU (#935): a jump under drive holds Enable for the leg that jumped, a
re-zero of another leg and a hub restart leave it held, and the way back needs no person: `cal zero --source imu` of the doubted leg, then the
hub's zero check with no camera still."""

import math
from types import SimpleNamespace
from unittest import mock

import numpy as np
import pytest

from host.calrun import calwrites, rezero, zerocheck
from host.calrun.rezero import TURN
from host.served.realsession import Session
from host.session import machsel
from tests.calfixtures import check_vc, verify_zeros
from tests.emufix import jump_one_status, powered, restart_keeper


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


def _refused(s) -> None:
    """Enable is refused for leg 0, asked once the released platform has come to rest (a moving one is refused before the gate is asked)."""
    end = s.clock.now() + 10.0
    while True:
        with pytest.raises(ValueError) as err:
            s.drive_power("enable")
        if "moving" not in str(err.value) or s.clock.now() > end:
            break
        s.clock.sleep(0.1)
    assert "continuity leg 0" in str(err.value) and s.keeper.doubted == (0,), err.value


def test_a_leg_that_jumped_under_drive_stays_held_until_itself_re_zeroed_and_checked_with_no_person(emu):
    s = emu
    s.clock.sleep(5.0)
    truth = _read(s)
    rezero.rezero(s, truth, range(6))  # the reference (the reads as they are)
    verify_zeros(s)
    mislabelled = truth.copy()
    mislabelled[0] += TURN  # what #929 leaves: leg 0's crank a turn off what its read says, the read on the reference
    rezero.rezero(s, mislabelled, [0])
    verify_zeros(s)
    s.clock.sleep(0.3)
    s.drive_power("enable")
    assert s.wait("on", 10.0), (s.status().state, s.status().fault)
    jump_one_status(s.machine.link.turns)
    assert s.wait(("stopped", "fault"), 10.0), (s.status().state, s.status().fault)
    s.drive_power("release", patience=10.0)
    assert s.wait("off", 10.0), (s.status().state, s.status().fault)
    _refused(s)

    rezero.rezero(s, _read(s), [3], keep_fraction=True)  # a landing-type zero of another leg proves nothing about leg 0 (#935)
    s.clock.sleep(0.3)
    _refused(s)
    restart_keeper(s)
    s.clock.sleep(0.3)
    _refused(s)

    eng = SimpleNamespace(s=s, m=s.machine, zero=None, ramp_deg=None, log=lambda _m: None, lock=s.runner.lock)
    calwrites.zero_apply(eng, [0], None, None, source="imu")  # pyright: ignore[reportArgumentType] — a stand-in engine
    s.clock.sleep(0.3)
    assert np.abs(_read(s) - truth).max() < math.radians(1.0), np.degrees(_read(s) - truth)  # no leg a turn (22.5 deg) off; they rest a sag away
    with mock.patch.object(zerocheck, "trusted_still", side_effect=ValueError("no board in view")):
        out = zerocheck.run(check_vc(s))
    assert not out["ok"] and out["by"] == "imu", out  # no leg a turn off, but the IMU never trusts a zero: doubted until a camera still does
    assert s.machine.zeros_unverified is not None
    verify_zeros(s)  # the camera still verifies them (the hub's own check, no person)
    s.clock.sleep(0.3)
    assert s.keeper.held is None and s.machine.hold_enable is None, (s.keeper.held, s.machine.hold_enable)
    s.drive_power("enable")
    assert s.wait("on", 10.0), (s.status().state, s.status().fault)
    s.drive_power("stop")
    assert s.wait("stopped", 10.0)
