"""STATUS.qok: after an unsafe reset the G474 may not know where some legs are. The host shows those legs' angles as unknown, writes no
TARGET, refuses Enable and Release (unforced) until every leg is valid; `reboot` carries its leg."""

import time

import numpy as np
import pytest

from host.link import wire
from host.cal.calib import IDENTITY
from host.link.linkio import Clock, EventLog
from host.machine import Status
from host.served.realmachine import RealMachine
from host.served.realsession import Session
from tests.fake_g474 import FakeG474
from tests.linkkit import IDENTITY_CRC, StubPipe, machine, until
from tests.test_realsession_safety import StubMachine, _read


def primed(state="on", qok=0x2F):
    pipe = StubPipe()
    m = RealMachine(lambda: pipe, IDENTITY, Clock(), EventLog(), link_timeout=0.05)
    m.tp, m.lost, m.up = pipe, None, True
    st = Status(np.full(6, 1.0), np.linspace(0.1, 0.6, 6), state, ("on",) * 6, None, False, 0.0, 0.0)
    m.msg = wire.StatusMsg(1, st, 0xF00D, IDENTITY_CRC, qok=qok)
    m.rx = m.clock.now()
    return m, pipe


def test_an_invalid_leg_is_reported_as_unknown_not_as_a_pose():
    m, _ = primed("off", qok=0x2F)
    st = m.status()
    assert np.isnan(st.q[4]) and np.isnan(st.t[4]) and np.isfinite(np.delete(st.q, 4)).all()
    assert m.msg is not None and m.qok == 0x2F and m.msg.bad_legs == [4]
    m2, _ = primed("off", qok=0x3F)
    assert np.isfinite(m2.status().q).all()


@pytest.mark.parametrize("state", ["off", "on"])
def test_no_target_is_written_while_a_leg_is_invalid_and_none_raises(state):
    m, pipe = primed(state)
    m.send(np.full(6, 0.01), 1.0)
    m.send(np.full(6, np.nan), 1.0)  # (what the host derives from a NaN read: dropped, not a ValueError that would kill the tick)
    assert pipe.sent() == [] and m.stats["dropped_qok"] == 2
    assert m.msg is not None
    m.msg = wire.StatusMsg(2, m.msg.status, 0xF00D, IDENTITY_CRC, qok=0x3F)
    m.send(np.full(6, 0.01), 1.0)
    assert len(pipe.sent()) == 1


def test_enable_is_refused_until_every_leg_is_valid_and_reboot_carries_its_leg():
    g = FakeG474(state="off", cfg=IDENTITY_CRC, qok=0x2F)
    m = machine(g).open()
    try:
        with pytest.raises(ValueError, match=r"enable: legs \[4\] have no valid position"):
            m.power("enable")
        assert g.powers == []
        for action, leg in (("reboot", None), ("reboot", 6), ("stop", 1)):
            with pytest.raises(ValueError):
                m.power(action, leg)
        m.power("reboot", 4)
        assert g.reboots == [4] and until(lambda: g.powers == ["reboot"])
        g.qok = 0x3F
        assert until(lambda: m.qok == 0x3F)
        m.power("enable")
        assert until(lambda: m.status().state == "on")
        with pytest.raises(ValueError, match="reboot: not while on"):
            m.power("reboot", 1)
    finally:
        m.close()


def test_the_release_guard_treats_an_invalid_leg_as_pose_unknown():
    s = Session(StubMachine(), IDENTITY, Clock(), EventLog())
    _read(s, [0, 0, 0, 0, 0, 0])  # level, fresh, known to the host
    s.machine.qok = 0x2F  # type: ignore[attr-defined]
    with pytest.raises(ValueError, match=r"legs \[4\] have no valid position"):
        s.drive_power("release")
    assert s.machine.powered == []  # type: ignore[attr-defined]
    s.drive_power("release", force=True)
    s.machine.qok = 0x3F  # type: ignore[attr-defined]
    s.drive_power("release")
    assert s.machine.powered == ["release", "release"]  # type: ignore[attr-defined]
    time.sleep(0)
