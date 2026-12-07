"""STATUS.qok: after an unsafe reset the G474 may not know where some legs are. The host shows those legs' angles as unknown, writes no
TARGET, refuses Enable until every leg is valid; `reboot` carries its leg."""

import time

import numpy as np
import pytest

from host.link import wire
from host.link.calmodel import IDENTITY
from host.link.linkio import Clock, EventLog
from host.link.wiremsg import Status
from host.machine.realmachine import RealMachine
from host.served.realsession import Session
from tests.fake_g474 import FakeG474
from tests.linkkit import IDENTITY_CRC, StubPipe, machine
from tests.waiting import holds_within
from tests.test_realsession_safety import StubMachine, _read


PATIENT = 0.05  # link s per wall s: the Enable and the reboot wait for the G474's REPLY (0.5 link s = 10 wall s), not for a speed


def primed(state="on", qok=0x2F):
    pipe = StubPipe()
    m = RealMachine(lambda: pipe, IDENTITY, Clock(), EventLog(), link_timeout=0.05)
    m.link.tp, m.link.lost, m.link.up = pipe, None, True
    st = Status(np.full(6, 1.0), np.linspace(0.1, 0.6, 6), state, ("on",) * 6, None, False, 0.0, 0.0)
    m.link.msg = wire.StatusMsg(1, st, 0xF00D, IDENTITY_CRC, qok=qok)
    m.link.rx = m.clock.now()
    return m, pipe


def test_an_invalid_leg_is_reported_as_unknown_not_as_a_pose():
    m, _ = primed("off", qok=0x2F)
    st = m.status()
    assert np.isnan(st.q[4]) and np.isnan(st.t[4]) and np.isfinite(np.delete(st.q, 4)).all()
    assert m.link.msg is not None and m.qok == 0x2F and m.link.msg.bad_legs == [4]
    m2, _ = primed("off", qok=0x3F)
    assert np.isfinite(m2.status().q).all()


@pytest.mark.parametrize("state", ["off", "on"])
def test_no_target_is_written_while_a_leg_is_invalid_and_none_raises(state):
    m, pipe = primed(state)
    m.send(np.full(6, 0.01), 1.0)
    m.send(np.full(6, np.nan), 1.0)  # (what the host derives from a NaN read: dropped, not a ValueError that would kill the tick)
    assert pipe.sent() == [] and m.stats["dropped_qok"] == 2
    assert m.link.msg is not None
    m.link.msg = wire.StatusMsg(2, m.link.msg.status, 0xF00D, IDENTITY_CRC, qok=0x3F)
    m.send(np.full(6, 0.01), 1.0)
    assert len(pipe.sent()) == 1


def test_enable_is_refused_until_every_leg_is_valid_and_reboot_carries_its_leg():
    g = FakeG474(state="off", cfg=IDENTITY_CRC, qok=0x2F)
    m = machine(g, scale=PATIENT).open()
    try:
        with pytest.raises(ValueError, match=r"enable: legs \[4\] have no valid position"):
            m.power("enable")
        assert g.powers == []
        for action, leg in (("reboot", None), ("reboot", 6), ("stop", 1)):
            with pytest.raises(ValueError):
                m.power(action, leg)
        m.power("reboot", 4)
        assert g.reboots == [4] and holds_within(lambda: g.powers == ["reboot"])
        g.qok = 0x3F
        assert holds_within(lambda: m.qok == 0x3F)
        m.power("enable")
        assert holds_within(lambda: m.status().state == "on")
        with pytest.raises(ValueError, match="reboot: not while on"):
            m.power("reboot", 1)
    finally:
        m.close()


def test_an_invalid_leg_does_not_hold_a_release():
    """No pose guard on a release (2.0's gearbox holds the plate, 12-01): a leg with no valid position does not hold it (the G474 confirms
    a release over unknown legs itself, FW_RELEASE_CONFIRM)."""
    s = Session(StubMachine(), IDENTITY, Clock(), EventLog())
    _read(s, [0, 0, 0, 0, 0, 0])
    s.machine.qok = 0x2F
    s.drive_power("release")
    assert s.machine.powered == ["release"]
    time.sleep(0)
