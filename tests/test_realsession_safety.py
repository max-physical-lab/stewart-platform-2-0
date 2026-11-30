"""The bring-up console's safety (host/served/realsession.py): `release` is refused whenever the platform's pose is not known to be level, SIGTERM and
SIGHUP run close() (which stops the drives). The host is the real one (IK/FK from rig.json); the machine is a stub."""


import numpy as np
import pytest

from host.cal.calib import IDENTITY
from host.link.linkio import Clock, EventLog
from host.machine import Status
from host.safety.powerrules import RELEASE_TILT
from host.served.realsession import Session


class StubMachine:
    lost = None

    def __init__(self):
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
    """The host has read the encoders at `pose` (mm, deg) `age` s ago."""
    h = s.host
    q = h.ik.solve(np.asarray(pose, float), np.zeros(6))
    h.lost = None
    h.enc = None
    h.tick(t, Status(np.full(6, t - age), q, "on", ("on",) * 6, None, False, t, 0.0))
    h.t = t


def test_release_is_refused_when_the_pose_is_unknown_stale_or_tilted_and_force_overrides(session):
    s, m = session, session.machine
    s.host.enc = None
    with pytest.raises(ValueError, match="encoders give no pose"):
        s.drive_power("release")  # no reads: measured() would say ZERO, which is level: a lie
    _read(s, [0, 0, 0, 0, 0, 0], age=1.0)
    with pytest.raises(ValueError, match="ms old"):
        s.drive_power("release")
    _read(s, [0, 0, 0, RELEASE_TILT + 4, 0, 0])
    with pytest.raises(ValueError, match="tilted"):
        s.drive_power("release")
    m.lost = "no status for 80 ms"  # the link is down: the last pose is not now
    _read(s, [0, 0, 0, 0, 0, 0])
    with pytest.raises(ValueError, match="pose is unknown.*no status for 80 ms"):
        s.drive_power("release")
    m.lost = None
    s.host.lost = "legs 1 are folded"
    with pytest.raises(ValueError, match="pose is unknown.*folded"):
        s.drive_power("release")
    assert m.powered == []
    s.drive_power("release", force=True)  # an operator with a hand on the plate
    assert m.powered == ["release"]
    s.host.lost = None
    _read(s, [0, 0, 0, 0, 0, 0])
    s.drive_power("release")  # level, known, fresh: released
    assert m.powered == ["release", "release"]


def test_force_is_the_release_guards_alone_and_a_leg_reaches_the_machine(session):
    s, m = session, session.machine
    m.powered.clear()
    with pytest.raises(ValueError, match="force overrides the release guard only"):
        s.drive_power("enable", force=True)  # (it used to be silently ignored)
    m.state = "fault"  # a reboot is for a fault or off machine (host/safety/powerrules.py STATES)
    s.drive_power("reboot", leg=3)
    assert m.powered == [("reboot", 3)]


