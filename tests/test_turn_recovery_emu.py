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
from host.safety.lastpose import Keeper
from host.served.realsession import Session
from host.session import machsel
from tests.calfixtures import check_vc, verify_zeros
from tests.emufix import jump_one_status, powered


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


def _restart_keeper(s) -> None:
    """A hub restart: a new keeper judges the file. boot_truth False, as on the bench (an emulator's own boot reads would be taken as truth, #346)."""
    path = s.keeper.path
    s.keeper.stop()
    s.keeper = Keeper(s.machine, path, s.log)
    s.runner.doubt = s.keeper.trip_driven
    s.start_keeper(s.calib, s.calib.rev, boot_truth=False)


def _refused(s) -> None:
    with pytest.raises(ValueError, match="continuity leg 0"):
        s.drive_power("enable")
    assert s.keeper.doubted == (0,)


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
    _restart_keeper(s)
    s.clock.sleep(0.3)
    _refused(s)

    eng = SimpleNamespace(s=s, m=s.machine, zero=None, ramp_deg=None, log=lambda _m: None, lock=s.runner.lock)
    calwrites.zero_apply(eng, [0], None, None, source="imu")  # pyright: ignore[reportArgumentType] — a stand-in engine
    s.clock.sleep(0.3)
    assert np.abs(_read(s) - truth).max() < math.radians(1.0), np.degrees(_read(s) - truth)  # no leg a turn (22.5 deg) off; they rest a sag away
    with mock.patch.object(zerocheck, "trusted_still", side_effect=ValueError("no board in view")):
        out = zerocheck.run(check_vc(s))
    assert out["ok"] and out["by"] == "imu", out
    s.clock.sleep(0.3)
    assert s.keeper.held is None and s.machine.hold_enable is None, (s.keeper.held, s.machine.hold_enable)
    s.drive_power("enable")
    assert s.wait("on", 10.0), (s.status().state, s.status().fault)
    s.drive_power("stop")
    assert s.wait("stopped", 10.0)
