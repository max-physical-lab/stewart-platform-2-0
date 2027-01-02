"""The `origin` row on the daemon path (#1526): a re-zero's ORIGIN goes out through sp2-daemon, and RtMachine writes the row the Python link
writes as it goes out (host/rtclient/machine.py origin): the turns, the CRC the board is to hold after it, and who asked
(host/cal/calstore.py origin_of), so the event log says who moved a leg's zero (parity log:origin). The G474's answer follows it as the
Python link's `reply` row (action origin, ok, text): a refused ORIGIN reads as refused, not as a moved zero."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace

import numpy as np
import pytest

from core.rig import rig_of
from hwc.motor.linkvocab import LinkError, Unanswered
from host.cal.calstore import origin_of
from hwc.motor.conn import RtRpcRefused
from host.link.calmodel import IDENTITY
from host.rtclient.machine import RtMachine
from kin.crank import CrankIK
from tests.rtstub import sp2_daemon_binary
from tests.test_rtclient_e2e import FakeG474Pty, named, wait_until
from hwc.motor.linkvocab import FAN_QUERY, MPWR_ON, NO_TURN, config_crc
from host.base.machines import QOK_ALL

ASKED = origin_of("manual", verb="calrun.zero.apply", who="alice", client="page #2")


@contextmanager
def _connected(kind: type[RtMachine], refuse: str | None = None) -> Iterator[tuple[RtMachine, FakeG474Pty]]:
    """`kind` opened on the real sp2-daemon over a FakeG474Pty that answers each ORIGIN (refused with `refuse` when given)."""
    q0 = CrankIK(rig_of()).solve(np.zeros(6))
    board = FakeG474Pty(q0, config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma))
    board.refuse_origin = refuse
    try:
        machine = kind(board.slave_path, IDENTITY, named(sp2_daemon_binary()), rate_hz=400.0, link_timeout=0.3).open()
        try:
            assert wait_until(lambda: machine.qok == QOK_ALL, 3.0)
            yield machine, board
        finally:
            machine.close()
    finally:
        board.close()


def _origin_row(machine: RtMachine) -> None:
    rows = machine.log.events("origin")
    want = replace(IDENTITY, turns=(1, *IDENTITY.turns[1:])).config().crc  # the calibration with leg 0 a turn on
    assert len(rows) == 1, rows
    row = rows[0]
    assert (row["turns"], row["cfg"]) == ({0: 1}, want), row
    assert {k: row[k] for k in ("source", "verb", "who", "client")} == ASKED, row


def _replies(machine: RtMachine) -> list[tuple[str, bool, str]]:
    return [(e["action"], e["ok"], e["text"]) for e in machine.log.events("reply")]


def test_the_daemons_origin_is_logged_with_its_turns_crc_and_who_asked():
    with _connected(RtMachine) as (machine, board):
        machine.origin({0: 1}, origin=ASKED)
        assert board.origins == [(1, *(NO_TURN,) * 5)], board.origins  # (legs not named keep their turn)
        _origin_row(machine)
        assert _replies(machine) == [("origin", True, "ok")]
        assert machine.calib.turns == (1, *IDENTITY.turns[1:])


def test_a_refused_origin_is_logged_as_refused_and_moves_no_zero():
    with _connected(RtMachine, refuse="origin: not while on") as (machine, board):
        with pytest.raises(ValueError, match="not while on"):
            machine.origin({0: 1}, origin=ASKED)
        assert board.origins == [(1, *(NO_TURN,) * 5)], board.origins  # (it reached the board, which refused it)
        _origin_row(machine)
        assert _replies(machine) == [("origin", False, "origin: not while on")]
        assert machine.calib.turns == IDENTITY.turns


class _StubClient:
    """A daemon client whose every RPC is refused with `text`, as sp2-daemon refuses in words."""

    connected = True

    def __init__(self, text: str) -> None:
        self._text = text

    def rpc(self, cmd, params=None, timeout_s=2.0):
        raise RtRpcRefused(self._text)


class _StubMachine(RtMachine):
    """An RtMachine never opened, its daemon client the stub above: `origin`/`_call_rpc` run, nothing is sent."""

    def __init__(self, text: str) -> None:
        super().__init__("stub", IDENTITY, named(sp2_daemon_binary()), rate_hz=400.0, link_timeout=0.3)
        self._stub = _StubClient(text)

    def _require_client(self):
        return self._stub


@pytest.mark.parametrize(
    "text,exc",
    [
        ("reply timeout", Unanswered),
        ("link lost: port closed", LinkError),
        ("refused: link offline", LinkError),
        ("refused: superseded by emergency stop", LinkError),
        ("refused: the link went down in the same round", LinkError),
    ],
)
def test_a_lost_origin_answer_is_unknown_not_the_boards_refusal(text, exc):
    """#2080: sp2-daemon's no-answer reports reach `origin` as LinkError (Unanswered for its reply timeout), never as the board's
    refusal: no `reply ok=False` row says the zero did not move, and the calibration is unpublished."""
    m = _StubMachine(text)
    with pytest.raises(exc):
        m.origin({0: 1}, origin=ASKED)
    assert m.log.events("reply") == []
    assert m.calib.turns == IDENTITY.turns


def test_an_adopt_the_daemon_never_sent_raises_instead_of_saying_the_board_holds_another():
    """#2103: `adopt` was answered by the daemon's queue drain while the link dropped in the same round: nothing was sent, so it is a lost
    link (LinkError), not the board holding another config (False, which reconcile closed the journal over)."""
    m = _StubMachine("refused: superseded by emergency stop")
    with pytest.raises(LinkError):
        m.adopt(IDENTITY)


@pytest.mark.parametrize(
    "text",
    [
        "origin: not while on",
        "motor power on refused: the supply went off 12 ms ago",
        "enable: not while on",
    ],
)
def test_a_board_answer_that_merely_contains_refused_is_still_the_boards(text):
    """No board answer begins `refused:` (the firmware's TARGET log lines do, but they never answer an RPC): only the daemon's not-sent
    form is a lost link."""
    m = _StubMachine(text)
    with pytest.raises(ValueError, match="refused|not while") as e:
        m.origin({0: 1}, origin=ASKED)
    assert not isinstance(e.value, LinkError)


def test_the_boards_own_refusal_keeps_its_type_and_row():
    m = _StubMachine("origin: not while on")
    with pytest.raises(ValueError, match="not while on"):
        m.origin({0: 1}, origin=ASKED)
    assert _replies(m) == [("origin", False, "origin: not while on")]
    assert m.calib.turns == IDENTITY.turns


@pytest.mark.parametrize("text,exc", [("reply timeout", LinkError), ("origin: not while on", ValueError)])
def test_the_kv_callers_see_the_same_two_outcomes(text, exc):
    """`fan`/`light`/`motor_power` read `_call_rpc` too: a lost answer is a LinkError (and caches no supply), the board's refusal
    stays a ValueError."""
    m = _StubMachine(text)
    with pytest.raises(exc):
        m.fan(FAN_QUERY)
    with pytest.raises(exc):
        m.motor_power(MPWR_ON)
    assert m.motor_supply() is None


def test_an_origin_with_no_daemon_has_no_row():
    machine = RtMachine("/nonexistent-g474", IDENTITY, named(sp2_daemon_binary()), rate_hz=400.0, link_timeout=0.3)
    with pytest.raises(LinkError):
        machine.origin({0: 1}, origin=ASKED)
    assert machine.log.events("origin") == [] and machine.log.events("reply") == []
