"""The handshake after a crash mid-rezero (rtcore/crates/sp2-daemon/src/serial_handshake.rs with host/calrun/reconcile.py journal_crcs): the G474 holds the config the journal was making
(an ORIGIN whose file write never landed). Stopped, it is accepted as it is, so reconcile can decide; without the journal's word it is
refused as before. A scripted G474 on a pty (tests/fake_g474.py)."""

import pytest

from host.link.calmodel import Calib
from host.base.clock import Clock
from host.base.linkvocab import LinkError
from host.base.eventlog import EventLog
from host.rtclient.machine import RtMachine
from tests.fake_g474 import FakeG474
from tests.rtstub import daemon_binary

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
    m = RtMachine(g.connect, BASE, daemon_binary(), clock, EventLog(clock=clock), link_timeout=0.5)
    m.adoptable = adoptable
    return m


def test_a_journaled_new_config_is_accepted_at_the_handshake_and_not_overwritten(stopped_on_new):
    m = _machine(stopped_on_new, frozenset({NEW.config().crc})).open()
    try:
        assert stopped_on_new.configs == []  # no CONFIG over it: reconcile decides from what it holds
        assert m.link.msg is not None and m.link.msg.cfg == NEW.config().crc and m.holds(NEW.config().crc)
        assert m.adopt(NEW) and m.expect == NEW.config().crc
    finally:
        m.close()


def test_without_the_journal_a_stopped_g474_with_another_config_is_refused(stopped_on_new):
    with pytest.raises(LinkError, match="config is not changed under power"):
        _machine(stopped_on_new).open()
    assert stopped_on_new.configs == []
