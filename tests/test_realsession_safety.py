"""The bring-up console's safety (host/served/realsession.py): `release` is refused whenever the platform's pose is not known to be level, SIGTERM and
SIGHUP run close() (which stops the drives). The host is the real one (IK/FK from rig JSON); the machine is a stub."""

import numpy as np
import pytest

from host.link.calmodel import IDENTITY
from host.base.clock import Clock
from host.base.eventlog import EventLog
from host.base.linkvocab import Status
from host.base.refused import Refused
from host.served.realsession import Session
from tests.machinestub import MachineStub


class StubMachine(MachineStub):
    def __init__(self):
        super().__init__()
        self.powered, self.closed, self.stop_on_close, self.state = [], False, None, "on"

    def status(self):
        return Status(np.zeros(6), np.zeros(6), self.state, ("on",) * 6, None, False, 0.0, 0.0)

    def power(self, action, leg=None):
        self.powered.append(action if leg is None else (action, leg))

    def close(self, stop=True):
        self.closed, self.stop_on_close = True, stop


@pytest.fixture(scope="module")
def session():
    return Session(StubMachine(), IDENTITY, Clock(), EventLog())


def _read(s, pose, t=0.0, age=0.0):
    """The host has read the encoders at rest at `pose` (mm, deg), last `age` s ago."""
    h = s.host
    q = h.ik.solve(np.asarray(pose, float), np.zeros(6))
    h.lost = None
    h.enc = None
    for at in (t - 0.01, t):  # (twice: a drive read once has no speed, so it is not known to be at rest)
        h.tick(at, Status(np.full(6, at - age), q, "on", ("on",) * 6, None, False, at, 0.0))
    h.t = t


def test_release_is_taken_whatever_the_pose(session):
    """2.0's 16:1 gearbox holds a released plate by its friction or lets it sink a little (user, 12-01): no reads, old reads, tilted,
    the link lost, legs folded: the release goes to the machine (only the state and the firmware's at-rest rule refuse it)."""
    s, m = session, session.machine
    s.host.enc = None
    s.drive_power("release")
    _read(s, [0, 0, 0, 0, 0, 0], age=1.0)
    s.drive_power("release")
    _read(s, [0, 0, 0, 20.0, 0, 0])
    s.drive_power("release")
    m.lost = "no status for 80 ms"
    s.drive_power("release")
    m.lost, s.host.lost = None, "legs 1 are folded"
    s.drive_power("release")
    assert m.powered == ["release"] * 5


def test_a_leg_reaches_the_machine(session):
    s, m = session, session.machine
    m.powered.clear()
    m.state = "fault"  # a reboot is for a fault or off machine (host/safety/powerrules.py STATES)
    s.drive_power("reboot", leg=3)
    assert m.powered == [("reboot", 3)]


@pytest.mark.parametrize("back, sent", [((), []), ((1,), []), ((3,), [("reboot", 3)]), (None, [("reboot", 3)])])
def test_a_reboot_is_sent_only_to_a_drive_that_answers_with_no_wait_standing(session, monkeypatch, back, sent):
    """#2026: refused, not answered ok. A G474 that does not report its drives (None) leaves the one way to find out: it is sent."""
    s, m = session, session.machine
    m.powered.clear()
    lost = Status(
        np.zeros(6), np.r_[np.zeros(3), np.nan, np.zeros(2)], "off", ("off",) * 6, None, False, 0.0, 0.0, back
    )
    monkeypatch.setattr(m, "status", lambda: lost)
    monkeypatch.setattr(m, "qok", 0x3F & ~(1 << 3))
    assert s.waiting is None
    if sent:
        s.drive_power("reboot", leg=3)
    else:
        with pytest.raises(Refused) as e:
            s.drive_power("reboot", leg=3)
        assert e.value.code == "no_motor_power"
    assert m.powered == sent
