"""The stop rows through the real sp2-daemon (#1303): each stop the daemon writes to the board comes back as one `stop_outcome` event
(rtcore stop_owed.rs), and RtMachine logs it as `stop` (the board took it), `stop_refused` (it answered with a refusal) or
`stop_failed` (not written, or no reply), with the cause that decided it. These are the rows the Python link logged in
host/rtclient/machine.py (rtcore migration, in git history)."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from core.rig import rig_of
from hwc.motor.clock import Clock
from hwc.motor.eventlog import EventLog
from hwc.motor import stopnote
from host.link.calmodel import IDENTITY
from host.rtclient.machine import RtMachine
from kin.crank import CrankIK
from tests.rtstub import sp2_daemon_binary
from tests.test_rtclient_e2e import FakeG474Pty, named, wait_until
from hwc.motor.linkvocab import config_crc
from host.base.machines import QOK_ALL


def _board() -> FakeG474Pty:
    q0 = CrankIK(rig_of()).solve(np.zeros(6))
    return FakeG474Pty(q0, config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma))


def _machine(board: FakeG474Pty) -> RtMachine:
    log = EventLog(clock=Clock())
    return RtMachine(board.slave_path, IDENTITY, named(sp2_daemon_binary()), log=log, rate_hz=400.0, link_timeout=0.3)


def _rows(m: RtMachine, kind: str, cause: str) -> list[dict[str, Any]]:
    return [e for e in m.log.events(kind) if e.get("cause") == cause]


def _stop_rows(m: RtMachine) -> list[tuple[str, str, str]]:
    return [(e["kind"], e.get("cause", ""), e.get("why", "")) for e in m.log.events() if e["kind"].startswith("stop")]


def test_a_board_found_on_at_connect_is_stopped_and_the_stop_is_logged_with_cause_connect() -> None:
    """The Python link logged `stop` (why "found on at connect") for the handshake's stop. The daemon writes it before any client is connected:
    the first client is told it (ipc.rs `Held`). The port holds STATUS frames the board sent before the daemon opened it, all from when it
    was off: the handshake must judge the board as it is now, on, and stop it (max-physical-lab/stewart-platform-2-0#1484: the port is
    flushed at open and the board is judged by a STATUS after the answer to the daemon's connect probe; the frames that cross the flush
    are rtcore/crates/sp2-daemon/src/serial_handshake.rs's unit test)."""
    board = _board()
    # Unread "off" STATUS frames pile up in the pty before the daemon opens it, as a port holds what nobody read. A macOS pty holds
    # 1022 bytes, 8 STATUS frames of 117 bytes: wait for 4, a backlog on any host.
    assert wait_until(lambda: board.statuses_sent >= 4, 2.0)
    board.state = "on"
    try:
        m: RtMachine = _machine(board).open()
        try:
            assert wait_until(lambda: _rows(m, "stop", "connect"), 3.0), (_stop_rows(m), m.log.events())
            [row] = _rows(m, "stop", "connect")
            assert "found On at connect" in row["why"] and "accepted" in row["why"], row
            assert board.stops_seen >= 1 and board.state == "stopped"
        finally:
            m.close(stop=False)
    finally:
        board.close()


def test_a_stop_the_board_refuses_is_logged_as_stop_refused_with_its_words() -> None:
    """The Python link logged `stop_refused` with the board's words. The G474 refuses a Stop not taken from its state (fw_power.c
    `stop_from`): an operator's Stop to a board that is off."""
    board = _board()
    try:
        m: RtMachine = _machine(board).open()
        try:
            assert wait_until(lambda: m.qok == QOK_ALL, 3.0), "no valid STATUS (#1443)"
            board.stop_reply = "refuse"
            m.power("stop")
            assert wait_until(lambda: _rows(m, "stop_refused", "operator"), 2.0), _stop_rows(m)
            [row] = _rows(m, "stop_refused", "operator")
            assert "stop: not while off" in row["why"], row
            assert _rows(m, "stop", "operator") == []
        finally:
            m.close(stop=False)
    finally:
        board.close()


def test_public_stop_reports_this_board_refusal_while_internal_stop_still_returns() -> None:
    board = _board()
    try:
        m: RtMachine = _machine(board).open()
        try:
            assert wait_until(lambda: m.qok == QOK_ALL, 3.0)
            board.stop_reply = "refuse"
            m.power("stop")  # internal caller keeps the engine ACK contract
            assert wait_until(lambda: _rows(m, "stop_refused", "operator"), 2.0)
            with stopnote.confirmed() as confirmation:
                m.power("stop")
                with pytest.raises(ValueError, match="stop: not while off"):
                    confirmation.wait()
            assert wait_until(lambda: len(_rows(m, "stop_refused", "operator")) == 2, 2.0)
        finally:
            m.close(stop=False)
    finally:
        board.close()


def test_public_stop_reports_no_reply_without_treating_status_as_an_ack() -> None:
    board = _board()
    try:
        m: RtMachine = _machine(board).open()
        try:
            assert wait_until(lambda: m.qok == QOK_ALL, 3.0)
            board.stop_reply = "silent"
            with stopnote.confirmed() as confirmation:
                m.power("stop")
                with pytest.raises(ValueError, match="no reply"):
                    confirmation.wait()
            assert board.stops_seen >= 1
            assert wait_until(lambda: _rows(m, "stop_failed", "operator"), 2.0)
        finally:
            board.stop_reply = "ok"
            m.close(stop=False)
    finally:
        board.close()


def test_close_stops_the_board_and_logs_the_stop_before_the_daemon_ends() -> None:
    """The Python client logged `stop` (why "close") for the close's stop. Once the session ends no client hears an outcome, so close()
    waits for it."""
    board = _board()
    try:
        m: RtMachine = _machine(board).open()
        assert wait_until(lambda: m.qok == QOK_ALL, 3.0), "no valid STATUS (#1443)"
        m.power("enable")
        assert wait_until(lambda: m.status().state == "on", 2.0)
        m.close()
        assert board.state == "stopped" and board.stops_seen >= 1
        assert _rows(m, "stop", "operator"), _stop_rows(m)
        assert m.log.events("stop_failed") == [], _stop_rows(m)
        assert m.log.events("closed"), "the close is logged once the telemetry was heard"
    finally:
        board.close()


def test_a_stop_the_board_never_answers_is_logged_as_stop_failed() -> None:
    """The Python client logged `stop_failed` for a stop it could not write. A stop written but never answered is not known to have
    reached the board either: the daemon tells it at its reply timeout."""
    board = _board()
    try:
        m: RtMachine = _machine(board).open()
        try:
            assert wait_until(lambda: m.qok == QOK_ALL, 3.0), "no valid STATUS (#1443)"
            board.stop_reply = "silent"
            m.power("stop")
            assert wait_until(lambda: _rows(m, "stop_failed", "operator"), 2.0), _stop_rows(m)
            [row] = _rows(m, "stop_failed", "operator")
            assert "no reply" in row["why"], row
        finally:
            board.stop_reply = "ok"
            m.close(stop=False)
    finally:
        board.close()


def test_the_brake_written_as_the_link_goes_down_is_logged_with_cause_link_loss() -> None:
    """The Python link logged `stop` (why "link lost") for the brake it wrote on a loss. The board goes silent: the daemon's link times out,
    and it writes the brake as it lets the port go."""
    board = _board()
    try:
        m: RtMachine = _machine(board).open()
        try:
            assert wait_until(lambda: m.qok == QOK_ALL, 3.0), "no valid STATUS (#1443)"
            board.muted = True
            assert wait_until(lambda: _rows(m, "stop", "link_loss"), 3.0), _stop_rows(m)
            [row] = _rows(m, "stop", "link_loss")
            assert "written as the link went down" in row["why"], row
        finally:
            m.close(stop=False)
    finally:
        board.close()


def test_a_brake_that_cannot_be_written_as_the_link_goes_down_is_logged_as_stop_failed() -> None:
    """The Python link logged `stop_failed` with the error when its loss brake could not be written. The board's end of the serial line
    closes: the daemon's reads and its brake write fail."""
    board = _board()
    try:
        m: RtMachine = _machine(board).open()
        try:
            assert wait_until(lambda: m.qok == QOK_ALL, 3.0), "no valid STATUS (#1443)"
            board.close()
            assert wait_until(lambda: _rows(m, "stop_failed", "link_loss"), 3.0), _stop_rows(m)
            [row] = _rows(m, "stop_failed", "link_loss")
            assert "not written as the link went down" in row["why"], row
            assert _rows(m, "stop", "link_loss") == [], _stop_rows(m)
        finally:
            m.close(stop=False)
    finally:
        board.close()
