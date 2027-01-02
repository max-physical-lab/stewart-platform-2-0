"""RtMachine.adopt and the daemon's expected config (#1331). A pending ORIGIN the board already holds is adopted with no CONFIG frame on the
wire, even while the board is ON (the firmware refuses a CONFIG unless OFF or BOOTING: firmware/g474/core/fw_config.c:55). The daemon then
expects the adopted config, so the CONFIG it sends after the board stops reporting it carries the adopted turns.

The real sp2-daemon runs against a fake G474 on a pty. The fake records every CONFIG it receives and refuses one while ON, as the firmware does."""

from __future__ import annotations

import time

import numpy as np

from hwc.motor import wire
from host.link import calmodel
from host.rtclient.machine import RtMachine
from tests.test_rtclient_e2e import FakeG474Pty, named, sp2_daemon_binary, wait_until
from hwc.motor.linkvocab import config_crc

BASE = calmodel.Calib((1, 2, 3, 4, 5, 6), (1, -1, 1, -1, 1, -1), (0, 1, -2, 3, 0, 5), (0.0,) * 6)
NEW = calmodel.Calib(
    BASE.legmap, BASE.sign, (0, 1, -2, 3, 0, 6), (0.0, 0.0, 0.0, 0.0, 0.0, 0.01)
)  # leg 5: one turn more
FOREIGN_CRC = NEW.config().crc ^ 0x5A5A5A5A  # a config the host never set


class ConfigRuleBoard(FakeG474Pty):
    """The fake G474 with the firmware's CONFIG rule: refused unless OFF or BOOTING (fw_config.c:55); otherwise applied and recorded.
    `q0`: its legs' reads (zeros by default)."""

    def __init__(self, cfg_crc: int, state: str, q0: np.ndarray | None = None) -> None:
        super().__init__(np.zeros(6) if q0 is None else q0, cfg_crc)
        self.state = state
        self.configs: list[wire.ConfigCmd] = []

    def set_board(self, state: str, cfg_crc: int) -> None:
        self.state, self.cfg_crc = state, cfg_crc

    def reboot(self) -> None:
        self.set_board("booting", 0)

    def handle_msg(self, msg: object) -> None:
        if not isinstance(msg, wire.ConfigCmd):
            super().handle_msg(msg)
            return
        if self.state not in ("off", "booting"):
            self.answer(msg.seq, False, "the machine is not off or booting: Release first")
            return
        self.configs.append(msg)
        self.set_board("off", config_crc(msg.addr, msg.sign, msg.turns, msg.current))
        self.answer(msg.seq, True, "ok")


def open_on_pending(board: ConfigRuleBoard, calib: calmodel.Calib = BASE, pending: calmodel.Calib = NEW) -> RtMachine:
    """RtMachine on the file's calibration (`calib`), with the journal's pending CRC (`pending`'s) adoptable, as machsel passes it at
    open; returned once its status carries the config CRC the board reports."""
    m = RtMachine(board.slave_path, calib, named(sp2_daemon_binary()), rate_hz=400.0, link_timeout=0.3)
    m.adoptable = frozenset({pending.config().crc})
    m.open()
    assert wait_until(lambda: m.msg is not None and m.msg.cfg == board.cfg_crc, 3.0), (
        f"the status's config CRC is not the board's: {m.msg and hex(m.msg.cfg)} (board {board.cfg_crc:#x}, host expects {m.expect:#x})"
    )
    return m


def _carries(sent: wire.ConfigCmd, calib: calmodel.Calib) -> bool:
    return tuple(sent.turns) == calib.turns and tuple(sent.addr) == calib.legmap and tuple(sent.sign) == calib.sign


def test_adopt_with_the_board_on_writes_no_config_and_the_daemon_then_expects_the_new_turns():
    board = ConfigRuleBoard(NEW.config().crc, "on")
    try:
        m: RtMachine = open_on_pending(board)
        try:
            assert m.adopt(NEW) is True and m.calib == NEW
            time.sleep(0.5)  # many status periods and resend windows
            assert board.configs == [], "adopt wrote a CONFIG to a board that holds the config, while ON"
            board.set_board("off", FOREIGN_CRC)  # the board now reports a config the host never set, while OFF
            assert wait_until(lambda: bool(board.configs), 3.0), (
                "the daemon sent no CONFIG to restore the adopted config"
            )
            assert _carries(board.configs[0], NEW), "the daemon's CONFIG does not carry the adopted (new) turns"
        finally:
            m.close()
    finally:
        board.close()


def test_after_adopt_a_silent_board_reboot_is_configured_with_the_new_turns():
    board = ConfigRuleBoard(NEW.config().crc, "on")
    try:
        m = open_on_pending(board)
        try:
            assert m.adopt(NEW) is True
            board.reboot()  # the G474 restarts: BOOTING, no config (CRC 0)
            assert wait_until(lambda: bool(board.configs), 3.0), "the daemon sent no CONFIG after the board rebooted"
            sent = board.configs[0]
            assert _carries(sent, NEW), "the CONFIG after the reboot does not carry the adopted (new) turns"
            assert config_crc(sent.addr, sent.sign, sent.turns, sent.current) == NEW.config().crc
        finally:
            m.close()
    finally:
        board.close()


def test_adopt_of_a_config_the_board_does_not_report_is_refused_with_its_reason_and_changes_nothing():
    board = ConfigRuleBoard(
        BASE.config().crc, "on"
    )  # the board still holds the file's config: the journal's ORIGIN never reached it
    try:
        m: RtMachine = open_on_pending(board)
        try:
            expect = m.expect
            assert m.adopt(NEW) is False and m.calib == BASE and m.expect == expect == BASE.config().crc
            refused = [e for e in m.log.ring if e["kind"] == "adopt_refused"]
            assert len(refused) == 1 and f"{BASE.config().crc:#010x}" in refused[0]["reason"], refused
            assert refused[0]["want"] == f"{NEW.config().crc:#010x}"
            board.set_board("off", FOREIGN_CRC)  # OFF now: the daemon may write, and must restore what it still expects
            assert wait_until(lambda: bool(board.configs), 3.0), (
                "the daemon sent no CONFIG to a board holding a foreign config"
            )
            assert _carries(board.configs[0], BASE), "a refused adopt changed the config the daemon restores"
        finally:
            m.close()
    finally:
        board.close()
