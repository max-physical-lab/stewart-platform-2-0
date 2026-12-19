"""The `origin` row on the daemon path (#1526): a re-zero's ORIGIN goes out through sp2-daemon, and RtMachine writes the row the Python link
writes as it goes out (host/machine/realmachine.py origin): the turns, the CRC the board is to hold after it, and who asked
(host/cal/calstore.py origin_of), so the event log says who moved a leg's zero (parity log:origin). The G474's answer follows it as the
Python link's `reply` row (action origin, ok, text): a refused ORIGIN reads as refused, not as a moved zero."""

from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import replace

import numpy as np
import pytest

from core.rig import rig_of
from host.base.linkvocab import LinkError
from host.cal.calstore import origin_of
from host.link import wire
from host.link.calmodel import IDENTITY
from host.rtclient.machine import RtMachine
from kin.crank import CrankIK
from tests.rtstub import sp2_daemon_binary
from tests.test_rtclient_e2e import FakeG474Pty, named, wait_until

ASKED = origin_of("manual", verb="calrun.zero.apply", who="alice", client="page #2")


@contextmanager
def _connected(kind: type[RtMachine], refuse: str | None = None) -> Iterator[tuple[RtMachine, FakeG474Pty]]:
    """`kind` opened on the real sp2-daemon over a FakeG474Pty that answers each ORIGIN (refused with `refuse` when given)."""
    q0 = CrankIK(rig_of()).solve(np.zeros(6))
    board = FakeG474Pty(q0, wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma))
    board.refuse_origin = refuse
    try:
        machine = kind(board.slave_path, IDENTITY, named(sp2_daemon_binary()), rate_hz=400.0, link_timeout=0.3).open()
        try:
            assert wait_until(lambda: machine.qok == wire.QOK_ALL, 3.0)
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
        assert board.origins == [(1, *(wire.NO_TURN,) * 5)], board.origins  # (legs not named keep their turn)
        _origin_row(machine)
        assert _replies(machine) == [("origin", True, "ok")]
        assert machine.calib.turns == (1, *IDENTITY.turns[1:])


def test_a_refused_origin_is_logged_as_refused_and_moves_no_zero():
    with _connected(RtMachine, refuse="origin: not while on") as (machine, board):
        with pytest.raises(ValueError, match="not while on"):
            machine.origin({0: 1}, origin=ASKED)
        assert board.origins == [(1, *(wire.NO_TURN,) * 5)], board.origins  # (it reached the board, which refused it)
        _origin_row(machine)
        assert _replies(machine) == [("origin", False, "origin: not while on")]
        assert machine.calib.turns == IDENTITY.turns


def test_an_origin_with_no_daemon_has_no_row():
    machine = RtMachine("/nonexistent-g474", IDENTITY, named(sp2_daemon_binary()), rate_hz=400.0, link_timeout=0.3)
    with pytest.raises(LinkError):
        machine.origin({0: 1}, origin=ASKED)
    assert machine.log.events("origin") == [] and machine.log.events("reply") == []
