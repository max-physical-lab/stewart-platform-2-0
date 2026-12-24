"""A recording on a served machine names the board image that made it (#1860): RtMachine's status carries the firmware id the G474 reports in
its STATUS, and ServedRecording.attach pins that id. The real sp2-daemon runs against the fake G474 of tests/test_rtclient_e2e.py on a pty."""

from __future__ import annotations

import numpy as np
import pytest

from host.link.calmodel import IDENTITY
from host.rtclient.machine import RtMachine
from host.served import realrecord
from tests.livestub import host_stub
from tests.rtstub import rt_machine, sp2_daemon_binary
from tests.test_rtclient_e2e import FakeG474Pty, named, wait_until

BOARD_FW = 0x9902286B


@pytest.fixture(autouse=True)
def _no_calibration_file(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(realrecord.tape, "calibration_identity", lambda: {"calibration_sha": "x"})


def _pinned_fw(machine: RtMachine) -> object:
    rec = realrecord.ServedRecording("board_fw", "label", {"kind": "session"})
    rec.attach(host_stub(), machine)
    return rec.meta["fw"]


def test_a_recording_pins_the_firmware_id_the_board_reports():
    board = FakeG474Pty(np.zeros(6), IDENTITY.config().crc, fw=BOARD_FW)
    try:
        machine = RtMachine(board.slave_path, IDENTITY, named(sp2_daemon_binary()), rate_hz=400.0, link_timeout=0.3)
        machine.open()
        try:
            assert wait_until(lambda: machine.msg is not None, 3.0)
            assert _pinned_fw(machine) == BOARD_FW
        finally:
            machine.close()
    finally:
        board.close()


def test_a_recording_with_no_status_heard_pins_an_unknown_firmware():
    assert _pinned_fw(rt_machine(IDENTITY)) is None
