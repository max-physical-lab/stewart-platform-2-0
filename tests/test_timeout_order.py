"""The order of the host's and the G474's timeouts (#1123, #1110 SC3): the host must give up, report or retry before the board holds.
Every number is read from its owner (the header through host/link/fwcfg.py, the host's from the module that uses it), so changing one
side alone fails here. The real link only: the emulator's link timeout is longer than FW_USB_QUIET on purpose (host/session/machsel.py)."""

from __future__ import annotations

from host.base.rate import FIRMWARE_HZ
from host.base.stallwatch import STALL_S
from host.link.fwcfg import const
from host.link.linkcore import LINK_TIMEOUT
from host.link.linkio import FW_SILENCE_S, REAL_WRITE_TIMEOUT, WORST_LOOP_GAP_S


def test_a_status_period_is_no_lost_link_and_a_lost_link_comes_before_the_boards_hold():
    assert 1 / FIRMWARE_HZ < LINK_TIMEOUT < const("USB_QUIET")


def test_a_stall_is_reported_before_it_costs_the_link():
    assert STALL_S < LINK_TIMEOUT


def test_a_write_at_its_budget_after_the_worst_loop_gap_does_not_leave_the_board_quiet():
    assert FW_SILENCE_S == const("USB_QUIET")
    assert REAL_WRITE_TIMEOUT + WORST_LOOP_GAP_S < const("USB_QUIET")
