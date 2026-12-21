"""Enable on rtcore is refused while the G474 holds a config that is not the calibration's (#1348): an ORIGIN it applied that the host has
not adopted yet (a journal's pending ORIGIN, or one whose reply was lost) leaves its whole turns differing from the calibration's, and
Enable would drive on them. The Python runner refuses while an ORIGIN is owed (host/machine/machine.py enable_held_refusal); on rtcore the
daemon owns the check, so a client that talks to it directly is refused too. The daemon also owns the CRCs it may leave on the board
(`adoptable`): the host's clearing of that set after reconcile reaches it.

The real sp2-daemon runs against the fake G474 of tests/test_rtclient_adopt.py on a pty."""

from __future__ import annotations

import pytest

from host.rtclient.conn import RtRpcRefused
from host.rtclient.machine import RtMachine
from tests.test_rtclient_adopt import BASE, NEW, ConfigRuleBoard, open_on_pending
from tests.test_rtclient_e2e import wait_until


def test_enable_is_refused_while_the_board_holds_an_unadopted_origin_and_allowed_once_adopted():
    board = ConfigRuleBoard(
        NEW.config().crc, "off"
    )  # the board applied the journal's ORIGIN; the host still runs the file's calibration
    try:
        m: RtMachine = open_on_pending(board)
        try:
            with pytest.raises(ValueError, match=f"{NEW.config().crc:#010x}"):
                m.power("enable")
            assert board.state == "off", "an Enable reached a board whose turns are not the calibration's"
            assert m.adopt(NEW) is True
            m.power("enable")
            assert wait_until(lambda: board.state == "on", 2.0), (
                "Enable after the board's config was adopted did not reach it"
            )
        finally:
            m.close()
    finally:
        board.close()


def test_the_daemon_refuses_a_direct_enable_while_the_board_holds_a_config_it_does_not_expect():
    board = ConfigRuleBoard(NEW.config().crc, "off")
    try:
        m: RtMachine = open_on_pending(board)
        try:
            assert m.client is not None
            with pytest.raises(RtRpcRefused, match=f"{BASE.config().crc:#010x}"):
                m.client.rpc("power", {"action": "enable"})
            assert board.state == "off", "the daemon forwarded an Enable over a config it does not expect"
        finally:
            m.close()
    finally:
        board.close()


def test_clearing_adoptable_after_open_reaches_the_daemon_and_the_board_is_configured_back():
    """realsession clears `adoptable` once reconcile has settled the journal (host/served/realsession.py): the pending CRC is then no
    longer the board's to keep. The daemon owns that set, so the clearing must reach it: a board OFF that still reports the pending CRC
    is then configured back to the calibration, where before it was left alone for the whole session."""
    board = ConfigRuleBoard(NEW.config().crc, "off")
    try:
        m: RtMachine = open_on_pending(board)
        try:
            assert board.configs == [], "the daemon wrote over the pending CRC while the journal was unsettled"
            m.adoptable = frozenset()
            assert wait_until(lambda: bool(board.configs), 3.0), (
                "clearing adoptable did not reach the daemon: no CONFIG"
            )
            sent = board.configs[0]
            assert tuple(sent.turns) == BASE.turns and board.cfg_crc == BASE.config().crc
        finally:
            m.close()
    finally:
        board.close()


def test_clearing_adoptable_while_the_link_is_down_is_taken_by_the_daemon():
    """The daemon answers `adoptable` while the link is down too (#1466): it writes nothing to the board. Refused there, the host's
    clearing after reconcile raised and the session failed to open. That the reconnect then sees the cleared set is the Rust test
    `an_adoptable_set_in_an_outage_is_taken_and_a_board_command_is_refused` (the reconnect itself is not run here: on Linux a pty
    reopened by the daemon never gets its STATUS, max-physical-lab/stewart-platform-2-0#1469)."""
    board = ConfigRuleBoard(NEW.config().crc, "off")
    try:
        m: RtMachine = open_on_pending(board)
        try:
            board.muted = True  # the board is detached: no STATUS, and the daemon's link goes down (link_timeout 0.3 s)
            assert wait_until(lambda: m.lost is not None, 3.0), (
                "the daemon's link did not go down with the board silent"
            )
            m.adoptable = frozenset()  # was refused with "refused: link offline"-style text, raising ValueError
            assert m.adoptable == frozenset()
            assert board.configs == []
        finally:
            m.close()
    finally:
        board.close()
