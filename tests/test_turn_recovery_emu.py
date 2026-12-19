"""#929's recovery end to end on the emulated G474 with its plate IMU (#935): a jump under drive holds Enable for the leg that jumped, a
re-zero of another leg and a hub restart leave it held. The way back is the doubted leg's own re-zero from the board (host/camera/visionzero.py:
tests/test_visionzero.py); the plate IMU no longer chooses a turn (#958)."""

import numpy as np
import pytest

from host.calrun import rezero
from host.calrun.rezero import TURN
from host.served.realsession import Session
from host.session import machsel
from tests.calfixtures import verify_zeros
from tests.emufix import powered, restart_keeper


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


def test_a_leg_that_jumped_under_drive_stays_held_after_another_legs_re_zero_and_a_restart(emu):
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
    assert s.emulator is not None
    s.emulator.command("fault 0 relabel 1")  # one STATUS with leg 0 a turn on (#1516)
    assert s.wait(("stopped", "fault"), 10.0), (s.status().state, s.status().fault)
    s.drive_power("release", patience=10.0)
    assert s.wait("off", 10.0), (s.status().state, s.status().fault)
    _refused(s)

    rezero.rezero(
        s, _read(s), [3], keep_fraction=True
    )  # a landing-type zero of another leg proves nothing about leg 0 (#935)
    s.clock.sleep(0.3)
    _refused(s)
    restart_keeper(s)
    s.clock.sleep(0.3)
    _refused(s)
