"""reconcile settles a pending ORIGIN by the config CRC the G474 reports (#1331), read through RtMachine itself: its status must carry the
board's CRC (the daemon's telemetry `cfg`), not the host's own `expect`, which is the file's CRC at open. Here the two differ, so a status
built from `expect` aborts a pending ORIGIN the board holds, and these tests catch it.

The real sp2-daemon runs against the fake G474 of tests/test_rtclient_adopt.py on a pty."""

import numpy as np

from host.calrun import zerojournal
from host.cal import calib as C
from host.cal.calstore import CalStore
from host.calrun import reconcile
from host.link import calmodel
from host.rtclient.machine import RtMachine
from tests.calfixtures import seed_cal
from tests.test_rtclient_adopt import ConfigRuleBoard, open_on_pending

BASE = calmodel.Calib((1, 2, 3, 4, 5, 6), (1, -1, 1, -1, 1, -1), (0, 1, -2, 3, 0, 5), (0.0,) * 6)
NEW = calmodel.Calib(
    BASE.legmap, BASE.sign, (0, 1, -2, 3, 0, 6), (0.0, 0.0, 0.0, 0.0, 0.0, 0.01)
)  # leg 5: one turn more, zero 0.01
WANT = np.array([0.0, 0.0, 0.0, 0.0, 0.0, 0.5])  # what leg 5 was asked to read
Q_OK = WANT - NEW.zero_error  # the legs' reads when the ORIGIN landed right
FLOOR0 = {5: 4}  # leg 5's whole turn before the operation (the file says 5)


def _journal(tmp_path):
    """A file at rev 1 (BASE) with a pending ORIGIN of leg 5 that a host died in the middle of."""
    path = tmp_path / "cal.json"
    seed_cal(BASE, path)
    store = CalStore(path, fullsync=False)
    store.begin("rezero", "host:rezero", zerojournal.payload([5], {5: 6}, WANT, NEW, FLOOR0), expect_rev=1, op_id="abc")
    return path, store


def test_the_status_carries_the_boards_config_crc_not_the_hosts():
    board = ConfigRuleBoard(NEW.config().crc, "on", Q_OK)
    try:
        m: RtMachine = open_on_pending(board)
        try:
            msg = m.msg
            assert m.expect == BASE.config().crc  # the host's own: the file's
            assert msg is not None and msg.cfg == NEW.config().crc  # the G474's: the config it holds
        finally:
            m.close()
    finally:
        board.close()


def test_a_pending_origin_the_board_holds_is_committed(tmp_path):
    path, store = _journal(tmp_path)
    calib = C.load(path)
    board = ConfigRuleBoard(NEW.config().crc, "on", Q_OK)
    try:
        m: RtMachine = open_on_pending(board, calib)
        try:
            out = reconcile.reconcile(m, store, calib)
            assert out.turns == NEW.turns and out.zero == NEW.zero and out.rev == 3 == store.rev()
            assert "pending" not in store.read()
            assert board.configs == [], "reconcile wrote a CONFIG to a board that holds the config, while ON"
        finally:
            m.close()
    finally:
        board.close()


def test_a_pending_origin_the_board_does_not_hold_is_aborted(tmp_path):
    path, store = _journal(tmp_path)
    calib = C.load(path)
    board = ConfigRuleBoard(BASE.config().crc, "on", Q_OK)
    try:
        m: RtMachine = open_on_pending(board, calib)
        try:
            assert reconcile.reconcile(m, store, calib) == calib
            on_disk = store.read()
            assert "pending" not in on_disk and on_disk["last_abort"]["rolled_back"] is True
        finally:
            m.close()
    finally:
        board.close()
