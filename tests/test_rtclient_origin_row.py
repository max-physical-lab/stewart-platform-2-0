"""The `origin` row on the daemon path (#1526): a re-zero's ORIGIN goes out through sp2-daemon, and RtMachine writes the row the Python link
writes as it goes out (host/machine/realmachine.py origin): the turns, the CRC the board is to hold after it, and who asked
(host/cal/calstore.py origin_of), so the event log says who moved a leg's zero (parity log:origin)."""

from __future__ import annotations

from dataclasses import replace

import numpy as np

from core.rig import rig_of
from host.cal.calstore import origin_of
from host.link import wire
from host.link.calmodel import IDENTITY
from host.rtclient.machine import RtMachine
from kin.crank import CrankIK
from tests.rtstub import sp2_daemon_binary
from tests.test_rtclient_e2e import FakeG474Pty, named, wait_until


def test_the_daemons_origin_is_logged_with_its_turns_crc_and_who_asked():
    q0 = CrankIK(rig_of()).solve(np.zeros(6))
    board = FakeG474Pty(q0, wire.config_crc(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.current_ma))
    try:
        machine = RtMachine(
            board.slave_path, IDENTITY, named(sp2_daemon_binary()), rate_hz=400.0, link_timeout=0.3
        ).open()
        try:
            assert wait_until(lambda: machine.qok == wire.QOK_ALL, 3.0)
            asked = origin_of("manual", verb="calrun.zero.apply", who="alice", client="page #2")
            machine.origin({0: 1}, origin=asked)
            assert board.origins == [(1, *(wire.NO_TURN,) * 5)], (
                board.origins
            )  # (it went out: legs not named keep their turn)
            rows = machine.log.events("origin")
            want = (
                replace(IDENTITY, turns=(1, *IDENTITY.turns[1:])).config().crc
            )  # the calibration with leg 0 a turn on
            assert len(rows) == 1, rows
            row = rows[0]
            assert (row["turns"], row["cfg"]) == ({0: 1}, want), row
            assert {k: row[k] for k in ("source", "verb", "who", "client")} == asked, row
        finally:
            machine.close()
    finally:
        board.close()
