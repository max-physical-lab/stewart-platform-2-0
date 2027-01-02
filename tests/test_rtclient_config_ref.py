"""#1513: sp2-daemon writes CONFIG on its own (a resend to a board that lost its config: a G474 reboot), so the reference that CONFIG names
is the one the host last sent it, and the host sends the keeper's (host/safety/lastpose.py `boot_ref`, `RefHolder`) whenever it moves: when
the keeper is built, at a seed, and at each pose it writes. The firmware picks each leg's whole turn nearest that reference
(firmware/g474/core/fw_turn.c), so a reference left where the hub started puts a leg that rested more than half a turn away a whole
turn off after the reboot.

The real sp2-daemon runs against the fake G474 of tests/test_rtclient_adopt.py on a pty."""

from __future__ import annotations

from typing import Any, cast

import numpy as np
import pytest

from hwc.motor import wire
from host.rtclient.machine import RtMachine
from host.safety.lastpose import Keeper
from tests.test_rtclient_adopt import BASE, ConfigRuleBoard
from tests.test_rtclient_e2e import named, sp2_daemon_binary, wait_until
from hwc.motor.linkvocab import NO_TURN, config_crc

Q0 = np.array([0.1, -0.1, 0.05, 0.21, -0.05, 0.15])  # the reads at the hub's start
Q1 = Q0 + np.array([0.0, 0.0, 0.0, 0.3, 0.0, -0.25])  # a rest more than half a turn (0.196 rad) from Q0 on legs 3 and 5


class MovingBoard(ConfigRuleBoard):
    """The CONFIG rule's board, whose reads a test moves, and which applies an ORIGIN as the firmware does: the turns it names, its CRC."""

    turns = list(BASE.turns)

    def move(self, q: np.ndarray) -> None:
        self._q = np.asarray(q, dtype=float).copy()

    def handle_msg(self, msg: object) -> None:
        if not isinstance(msg, wire.OriginCmd):
            super().handle_msg(msg)
            return
        self.turns = [t if k == NO_TURN else k for t, k in zip(self.turns, msg.turns, strict=True)]
        self.cfg_crc = config_crc(BASE.legmap, BASE.sign, self.turns, BASE.current_ma)
        self.answer(msg.seq, True, "ok")


def _resent_ref(board: MovingBoard) -> tuple:
    """The q_ref of the CONFIG the daemon sends once the board loses its config (a reboot)."""
    n = len(board.configs)
    board.reboot()
    assert wait_until(lambda: len(board.configs) > n, 3.0), "the daemon sent no CONFIG to the rebooted board"
    q_ref = board.configs[-1].q_ref
    assert q_ref is not None, "the resent CONFIG names no reference"
    return tuple(q_ref)


def test_the_config_after_a_reboot_names_the_pose_the_keeper_last_wrote(tmp_path):
    board = MovingBoard(BASE.config().crc, "off", Q0)
    try:
        m = RtMachine(board.slave_path, BASE, named(sp2_daemon_binary()), rate_hz=400.0, link_timeout=0.3)
        m.open()
        try:
            assert wait_until(lambda: m.msg is not None and m.qok == 0x3F, 3.0), "no reads from the board"
            keeper = Keeper(
                cast(Any, m), str(tmp_path / "last_pose.json")
            )  # (untyped, as the served session hands its machine over: host/served/realsession.py)
            assert _resent_ref(board) == pytest.approx(tuple(BASE.home_crank()), abs=1e-6), (
                "with no reference written yet the CONFIG names home"
            )
            assert wait_until(lambda: m.qok == 0x3F, 3.0)
            keeper.seed(m.calib, 1)
            assert _resent_ref(board) == pytest.approx(tuple(Q0), abs=1e-6), "the seed's pose did not reach the daemon"
            for k in range(
                1, 7
            ):  # the plate moves to rest elsewhere, in steps the crank can make (each under half a turn): no relabel
                q = Q0 + (Q1 - Q0) * k / 6
                board.move(q)
                assert wait_until(lambda q=q: m.qok == 0x3F and np.allclose(m.status().q, q), 3.0)
            assert m.jumps == 0
            keeper.housekeep(flush=True)
            assert _resent_ref(board) == pytest.approx(tuple(Q1), abs=1e-6), (
                "the pose the keeper wrote did not reach the daemon: the CONFIG names where the hub started"
            )
            assert wait_until(lambda: m.qok == 0x3F, 3.0)
            m.origin(
                {5: BASE.turns[5] + 1}
            )  # a whole turn more on leg 5: the file's frame is not the calibration's until a seed
            assert _resent_ref(board) == pytest.approx(tuple(m.calib.home_crank()), abs=1e-6), (
                "after an ORIGIN the CONFIG still names the pose of the old frame (a whole turn off on leg 5), not home, as the Python link would"
            )
        finally:
            m.close()
    finally:
        board.close()
