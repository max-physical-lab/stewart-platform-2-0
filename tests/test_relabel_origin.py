"""Whole-turn changes, refusal, and uncertain outcomes through the Rust daemon and the board wire."""

from contextlib import contextmanager
from dataclasses import replace

import pytest

from host.link.calmodel import Calib
from host.rtclient.machine import RtMachine
from tests.fake_g474 import FakeG474
from tests.rtstub import daemon_binary
from tests.test_rtclient_e2e import wait_until
from host.base.machines import QOK_ALL

BASE = Calib((1, 2, 3, 4, 5, 6), (1, -1, 1, -1, 1, -1), (0, 1, -2, 3, 0, 5), (0.0,) * 6)
NEW = replace(BASE, turns=(0, 1, -2, 3, 0, 6))
WAIT_S = 3.0


@contextmanager
def connected():
    board = FakeG474(state="off")
    try:
        machine = RtMachine(board.device, BASE, daemon_binary(), link_timeout=0.5).open()
        try:
            assert wait_until(
                lambda: (
                    board.last_config is not None
                    and machine.qok == QOK_ALL
                    and reported_crc(machine) == BASE.config().crc
                ),
                WAIT_S,
            )
            yield machine, board
        finally:
            machine.close()
    finally:
        board.close()


def reported_crc(machine: RtMachine) -> int | None:
    status = machine.msg
    return None if status is None else status.cfg


def test_a_restored_calibration_relabels_turns_by_origin():
    with connected() as (machine, board):
        machine.set_calib(NEW)
        assert [tuple(frame.turns) for frame in board.origins] == [NEW.turns]
        assert board.last_config is not None and board.last_config.turns == NEW.turns
        assert wait_until(lambda: reported_crc(machine) == NEW.config().crc, WAIT_S)
        assert machine.calib == NEW


def test_enable_is_refused_before_crossing_the_wire_with_unexpected_turns():
    with connected() as (machine, board):
        board.sticky_cfg = True
        board.cfg = NEW.config().crc
        assert wait_until(lambda: reported_crc(machine) == NEW.config().crc, WAIT_S)
        with pytest.raises(ValueError, match="whole turns are not the calibration"):
            machine.power("enable")
        assert "enable" not in board.powers


def test_a_fractional_zero_change_keeps_turns_without_sending_an_origin():
    with connected() as (machine, board):
        new = replace(BASE, zero=(0.1,) * 6)
        machine.set_calib(new)
        assert board.origins == []
        assert reported_crc(machine) == BASE.config().crc
        assert machine.calib == new


def test_a_lost_origin_reply_does_not_publish_or_reissue_the_calibration():
    with connected() as (machine, board):
        board.drop_next_origin_reply = True
        with pytest.raises(ValueError, match="cal_pending: daemon calibration not confirmed"):
            machine.set_calib(NEW)
        assert [tuple(frame.turns) for frame in board.origins] == [NEW.turns]
        assert board.origin_crcs == [NEW.config().crc]  # The board applied it before its reply disappeared.
        assert machine.calib == BASE
        with pytest.raises(ValueError, match="cal_pending"):
            machine.power("enable")
        assert "enable" not in board.powers
