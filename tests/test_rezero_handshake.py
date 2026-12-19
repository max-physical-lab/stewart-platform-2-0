"""The handshake after a crash mid-rezero (rtcore/crates/sp2-daemon/src/serial_handshake.rs with host/calrun/reconcile.py journal_crcs): the G474 holds the config the journal was making
(an ORIGIN whose file write never landed). Stopped, it is accepted as it is, so reconcile can decide; without the journal's word it is
refused as before. A scripted G474 on a pty (tests/fake_g474.py)."""

import pytest

from host.link.calmodel import Calib
from host.base.clock import Clock
from host.base.eventlog import EventLog
from host.rtclient.machine import RtMachine
from tests.fake_g474 import FakeG474
from tests.rtstub import daemon_binary
from tests.waiting import first_value, wait_until

BASE = Calib((1, 2, 3, 4, 5, 6), (1, -1, 1, -1, 1, -1), (0, 1, -2, 3, 0, 5), (0.0,) * 6)
NEW = Calib(BASE.legmap, BASE.sign, (0, 1, -2, 3, 0, 6), (0.0,) * 6)


@pytest.fixture
def stopped_on_new():
    g = FakeG474(
        state="stopped", cfg=NEW.config().crc
    )  # the G474 holds the new frame: ORIGIN applied, the file never got it
    yield g
    g.close()


def _machine(g, adoptable=frozenset()):
    clock = Clock()
    m = RtMachine(g.device, BASE, daemon_binary(), clock, EventLog(clock=clock), link_timeout=0.5)
    m.adoptable = adoptable
    return m


def test_a_journaled_new_config_is_accepted_at_the_handshake_and_not_overwritten(stopped_on_new):
    m = _machine(stopped_on_new, frozenset({NEW.config().crc})).open()
    try:
        board = first_value(lambda: m.msg, 3.0, "the accepted stopped status")
        assert board.cfg == NEW.config().crc
        assert stopped_on_new.configs == []
        assert m.expect == BASE.config().crc and not m.holds(NEW.config().crc)
        assert m.adopt(NEW) and m.expect == NEW.config().crc
        assert m.holds(NEW.config().crc) and stopped_on_new.configs == []
    finally:
        m.close()


def test_without_the_journal_a_stopped_g474_with_another_config_is_refused(stopped_on_new):
    m = _machine(stopped_on_new).open()
    try:
        refusal = f"refused CONFIG while Stopped with foreign cfg {NEW.config().crc:#010x}"
        wait_until(lambda: refusal in (m.lost or ""), 3.0, refusal)
        assert m.msg is None and stopped_on_new.configs == []
    finally:
        m.close(stop=False)
