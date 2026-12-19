"""The whole-turn check across a switched G474's slow boot (#599): after an MCU reset the core waits FW_UP_READY before it reads (STATUS with no angles for
about 2 s), and a whole-turn error that shows up on a later read, not the first, must be held like one on the first (host/link/turnjump.py `SETTLE`)."""

import math

import pytest

from host.calrun import rezero
from host.emu.board import Board
from host.machine.machine import check_enable
from host.served.realsession import Session
from host.session import machsel
from tests.emufix import powered, wait_booted

TRUTH3 = math.radians(1.4)


@pytest.fixture(
    params=["0", "1"], ids=["python", "daemon"]
)  # both runners: an emu session runs Python unless SP2_RTCORE says so (#1507)
def emu(request, tmp_path, monkeypatch):
    monkeypatch.setenv("SP2_RTCORE", request.param)
    reboot = (
        Board.reboot
    )  # a reset of a `powered` board boots the switched core (the bench's: its power-up wait), the supply as it stood
    monkeypatch.setattr(Board, "reboot", lambda self, cause: reboot(self, cause, switched=True))
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    s = Session.open(
        machsel.parse("emu"), scale=0.25, emu=powered({"plant": "crude", "seed": 3}), prepare=False, continuity=True
    )
    try:
        yield s
    finally:
        s.close()


def test_a_whole_turn_flip_after_a_slow_boots_first_read_is_held_not_followed(emu):
    s = emu
    wait_booted(s)
    truth = s.machine.status().q.copy()
    truth[3] = TRUTH3
    rezero.rezero(s, truth, [3])
    s.clock.sleep(0.3)
    s.emulator.command("fault 3 turn -1")
    s.emulator.command("reboot 2")
    assert s.wait("off", 30.0)
    s.clock.sleep(
        4.0
    )  # (past the boot's wait and the keeper's next passes: the old code followed the flip within ~2.5 link s)
    assert s.machine.jumps >= 1, "the flip was not counted as a relabel"
    check_enable(s.machine)  # #1559: the turn doubt is motion-only; the gate sets the hold and does not refuse Enable
    assert "continuity leg 3 k=-1" in (s.machine.hold_enable or "")
