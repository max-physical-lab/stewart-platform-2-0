"""A whole-turn relabel the G474 owes goes as an ORIGIN, never as a CONFIG's turns (#524: a CONFIG keeps the angle of a leg that has one, so
the turns it names reach nothing; the frame would read the old turn while the CRC said the new one). Owed when an ORIGIN's fate is unknown
(lost in flight) or a calibration with other turns is set (a restore); sent once the G474 holds our config, is off and every leg has its
angle; and an Enable is refused until it is set. A scripted G474 on a pty (tests/fake_g474.py, which applies an ORIGIN to its wiring's CRC)."""

import time

import pytest

from host.link.calmodel import Calib
from host.base.clock import Clock
from host.base.eventlog import EventLog
from host.rtclient.machine import RtMachine
from tests.fake_g474 import FakeG474
from tests.rtstub import daemon_binary

BASE = Calib((1, 2, 3, 4, 5, 6), (1, -1, 1, -1, 1, -1), (0, 1, -2, 3, 0, 5), (0.0,) * 6)
NEW = Calib(BASE.legmap, BASE.sign, (0, 1, -2, 3, 0, 6), (0.0,) * 6)  # leg 5's whole turn differs
WAIT_S = 3.0


@pytest.fixture
def g474():
    g = FakeG474(
        state="off", cfg=BASE.config().crc
    )  # the G474 holds the old frame, every leg with its angle (qok 0x3F)
    yield g
    g.close()


def _machine(g, calib=NEW):
    clock = Clock()
    return RtMachine(g.connect, calib, daemon_binary(), clock, EventLog(clock=clock), link_timeout=0.5)


def _until(pred, what):
    end = time.monotonic() + WAIT_S
    while time.monotonic() < end:
        if pred():
            return
        time.sleep(0.01)
    raise AssertionError(what)


def test_an_owed_relabel_is_sent_as_an_origin_once_the_g474_holds_our_config_and_is_off(g474):
    m = _machine(g474)
    m.link.relabel = NEW.turns  # e.g. the ORIGIN of a re-zero whose reply was lost: its turns stay owed
    m.open()
    try:
        _until(lambda: g474.origins, "no ORIGIN was sent for the owed turns")
        _until(lambda: m.link.relabel is None, "the owed relabel was sent but not cleared on its REPLY")
        assert tuple(g474.origins[0].turns) == NEW.turns  # absolute: every leg's whole turn, not the CONFIG's window
        assert g474.last_config.turns == NEW.turns and m.link.msg is not None and m.link.msg.cfg == NEW.config().crc
    finally:
        m.close()


def test_an_enable_is_refused_while_a_relabel_is_owed(g474):
    m = _machine(g474)
    m.link.relabel = NEW.turns
    m.open()
    try:
        _until(lambda: m.link.msg is not None, "no STATUS")
        g474.origins.clear()
        m.link.relabel = (
            NEW.turns
        )  # owed again (the relabel above was sent): the gate refuses before any frame goes out
        with pytest.raises(ValueError, match="the whole turns are not yet set"):
            m.power("enable")
        assert g474.powers == []  # nothing was sent to the drives
    finally:
        m.close()


def test_a_restored_calibration_with_other_turns_owes_its_origin_and_one_with_the_same_turns_owes_nothing(g474):
    m = _machine(g474, BASE)
    m.open()
    try:
        _until(lambda: m.link.msg is not None, "no STATUS")
        m.set_calib(replace_zero(BASE, (0.1,) * 6))  # the same turns (a zero edit): nothing owed
        assert m.link.relabel is None
        m.set_calib(NEW)  # other turns: owed as an ORIGIN
        assert m.link.relabel == NEW.turns
    finally:
        m.close()


def test_an_origin_whose_reply_is_lost_owes_its_turns_again(g474):
    m = _machine(g474)
    m.link.lost = (
        "no reply to origin"  # the loss of a link with an ORIGIN in flight (realmachine.origin: the fate is unknown)
    )
    m.link.end_origin(BASE, applied=False)
    assert m.link.relabel == NEW.turns and m.link.calib == NEW  # the calibration stays what the lost ORIGIN was making
    m.link.lost = None
    m.link.end_origin(NEW, applied=True)
    assert m.link.relabel is None  # applied: nothing owed


def replace_zero(c: Calib, zero) -> Calib:
    from dataclasses import replace

    return replace(c, zero=tuple(zero))
