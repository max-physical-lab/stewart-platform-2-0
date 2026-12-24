"""A record of a served machine names the board image that made it: RtMachine's status carries the firmware id the G474 reports in its STATUS
and ServedRecording.attach pins that id (#1860); the link log has it in a `firmware` row (#1893). The real sp2-daemon runs against the fake G474
of tests/test_rtclient_e2e.py on a pty."""

from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pytest

from bench import catalog
from host.analysis import followfault
from host.base.eventlog import EventLog
from host.link.calmodel import IDENTITY
from host.rtclient.machine import RtMachine
from host.served import realrecord
from tests.livestub import host_stub
from tests.rtstub import rt_machine, sp2_daemon_binary
from tests.test_rtclient_e2e import FakeG474Pty, named, wait_until

BOARD_FW, OTHER_FW = 0x9902286B, 0x1D0C0DE5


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


def test_the_link_log_names_the_board_image_to_the_tools_that_read_it(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    path = tmp_path / "links" / "link-20261224-120000.jsonl"
    log = EventLog(path)
    board = FakeG474Pty(np.zeros(6), IDENTITY.config().crc, fw=BOARD_FW)
    try:
        machine = RtMachine(
            board.slave_path, IDENTITY, named(sp2_daemon_binary()), rate_hz=400.0, link_timeout=0.3, log=log
        )
        machine.open()
        try:
            assert wait_until(lambda: bool(log.events("firmware")), 3.0), "the log never named the board's image"
            board.state = "enabling"
            assert wait_until(lambda: any(e["state"] == "enabling" for e in log.events("state")), 3.0)
            board.fw = OTHER_FW  # another image under the same session: a flash
            assert wait_until(lambda: len(log.events("firmware")) == 2, 3.0)
        finally:
            machine.close()
    finally:
        board.close()
        log.close()
    assert [(e["fw"], e["was"]) for e in log.events("firmware")] == [(BOARD_FW, None), (OTHER_FW, BOARD_FW)]

    scan = followfault.Scan()
    followfault.scan_log(path, scan)
    assert dict(scan.firmwares) == {f"0x{BOARD_FW:08X}": 1}  # the Enable came under the first
    catalog.main(["--root", str(tmp_path), "--json", "--fw", str(OTHER_FW)])
    assert [json.loads(line)["name"] for line in capsys.readouterr().out.splitlines()] == [path.name]


def test_a_fault_standing_as_the_hub_connects_is_counted_under_the_board_image(tmp_path: Path):
    """The daemon tells the board's state before its first telemetry, so the fault's row comes before the `firmware` row."""
    path = tmp_path / "link-20261224-120000.jsonl"
    log = EventLog(path)
    board = FakeG474Pty(np.zeros(6), IDENTITY.config().crc, fw=BOARD_FW)
    board.fault = "leg 2: drive does not follow F5 (read still for 160 ms, target moved 0.71 deg)"
    board.state = "fault"
    try:
        machine = RtMachine(
            board.slave_path, IDENTITY, named(sp2_daemon_binary()), rate_hz=400.0, link_timeout=0.3, log=log
        )
        machine.open()
        try:
            assert wait_until(lambda: bool(log.events("firmware")) and bool(log.events("state")), 3.0)
        finally:
            machine.close()
    finally:
        board.close()
        log.close()
    scan = followfault.Scan()
    followfault.scan_log(path, scan)
    assert [(f.leg, f.fw) for f in scan.faults] == [(2, f"0x{BOARD_FW:08X}")]


def test_a_lost_link_has_no_firmware_id_and_the_board_that_comes_back_is_named_by_its_own():
    board = FakeG474Pty(np.zeros(6), IDENTITY.config().crc, fw=BOARD_FW)
    try:
        machine = RtMachine(board.slave_path, IDENTITY, named(sp2_daemon_binary()), rate_hz=400.0, link_timeout=0.3)
        machine.open()
        try:
            assert wait_until(lambda: machine.msg is not None, 3.0)
            for back in (BOARD_FW, OTHER_FW):  # the same image, then a board reset into another
                frames: list[tuple[bool, int]] = []
                machine.telemetry_cb = lambda s, seen=frames: seen.append((s.link_up, s.fw))
                board.muted = True
                assert wait_until(lambda seen=frames: (False, 0) in seen, 3.0), "the link never went down"
                assert machine.msg is None and _pinned_fw(machine) is None
                board.fw = back
                board.muted = False
                assert wait_until(lambda: machine.msg is not None, 5.0)
                assert _pinned_fw(machine) == back
                after = frames[frames.index((False, 0)) :]
                assert set(after) == {(False, 0), (True, back)}, "a frame of the new connection named another image"
        finally:
            machine.close()
    finally:
        board.close()
    assert [(e["fw"], e["was"]) for e in machine.log.events("firmware")] == [(BOARD_FW, None), (OTHER_FW, BOARD_FW)]
