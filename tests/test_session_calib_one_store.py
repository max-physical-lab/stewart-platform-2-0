"""#846: the calibration the session holds is the machine's, one store. Writing it on the session writes the machine's (what the G474 is expected to
hold). `Host.cal`, the running zero, stays apart."""

from host.link.calmodel import IDENTITY
from host.served.realsession import Session
from host.base.clock import Clock as LinkClock
from host.base.eventlog import EventLog
from tests.machinestub import MachineStub


def test_the_sessions_calibration_is_the_machines():
    from dataclasses import replace

    s = Session(MachineStub(), IDENTITY, LinkClock(), EventLog())
    assert s.calib is s.machine.calib is IDENTITY
    new = replace(IDENTITY, rev=7)
    s.calib = new
    assert s.machine.calib is new  # (written on the session: the machine's)
    newer = replace(IDENTITY, rev=8)
    s.machine.calib = newer
    assert s.calib is newer  # (written on the machine: the session's)


def test_the_link_log_names_each_rev_the_session_takes():
    """#1063: a shadow replay switches its zeros where the log says the host did."""
    from dataclasses import replace

    s = Session(MachineStub(), IDENTITY, LinkClock(), EventLog())
    for rev in (7, 7, 8):
        s.calib = replace(IDENTITY, rev=rev)
    assert [e["rev"] for e in s.log.events("calibration")] == [7, 8]
