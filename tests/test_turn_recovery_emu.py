"""A whole-turn read under drive makes the Rust guard stop the emulated G474 and doubt its pose. Re-zeroing one other leg and restarting the
reference keeper must leave Enable held for the remaining legs (#935, #1555). Camera recovery itself is covered in tests/test_visionzero.py."""

import numpy as np
import pytest

from host.served import sessionopen
from hwc.serve.refused import Refused
from host.cal import zerogate
from host.calrun import rezero
from host.calrun.rezero import TURN
from host.safety.powerrules import HELD_HINTS
from host.session import machsel
from tests.calfixtures import verify_zeros
from tests.emufix import SCALE, powered, restart_keeper


@pytest.fixture
def emu(tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    s = sessionopen.open_session(
        machsel.parse("emu"), scale=SCALE, emu=powered({"seed": 3}), prepare=False, continuity=True
    )
    try:
        yield s
    finally:
        s.close()


def _read(s) -> np.ndarray:
    return s.machine.status().q + s.calib.zero_error


def _motion_only(s, cause: str, doubted: tuple[int, ...]) -> None:
    """The turn doubt is motion-only (#1559, #1599): once the released platform settles, Enable is admitted and the drives hold where they
    read. The hold stands for motion: every move is refused with its reason and the page's words."""
    end = s.clock.now() + 10.0
    while True:
        try:
            s.drive_power("enable")
            break
        except Refused as err:
            if err.code != "moving" or s.clock.now() > end:
                raise
            s.clock.sleep(0.1)
    assert s.wait("on", 10.0), (s.status().state, s.status().fault)
    assert s.keeper.doubted == doubted
    refusal = zerogate.hold_refusal(s.machine)
    assert refusal is not None and cause in refusal and HELD_HINTS["turn_doubt"] in refusal, refusal
    s.drive_power("release", patience=10.0)
    assert s.wait("off", 10.0), (s.status().state, s.status().fault)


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
    _motion_only(s, "guard trip (the G474 read a whole turn under drive (leg 0", tuple(range(6)))

    rezero.rezero(
        s, _read(s), [3], keep_fraction=True
    )  # a landing-type zero of another leg proves nothing about leg 0 (#935)
    s.clock.sleep(0.3)
    remaining = (0, 1, 2, 4, 5)
    _motion_only(s, "continuity leg 0 turn unknown", remaining)
    restart_keeper(s)
    s.clock.sleep(0.3)
    _motion_only(s, "continuity leg 0 turn unknown", remaining)
