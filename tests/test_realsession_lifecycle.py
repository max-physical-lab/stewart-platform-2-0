"""Session.open and Session.close (host/served/realsession.py) when a step fails: the machine is let go in every case, and close() still
stops the machine when the steps before it raise. The machine is a stub; open() gets a stub for its link."""

import numpy as np
import pytest

from host.link.calmodel import IDENTITY
from host.link.linkio import Clock, EventLog
from host.link.wiremsg import Status
from host.served import realsession
from host.served.realsession import Session
from host.session import machsel


class StubMachine:
    lost = None
    reader_failed = None

    def __init__(self):
        self.closed, self.stop_on_close = False, None

    def status(self):
        return Status(np.zeros(6), np.zeros(6), "on", ("on",) * 6, None, False, 0.0, 0.0)

    def close(self, stop=True):
        self.closed, self.stop_on_close = True, stop

    def hear(self, latency):  # (a RealMachine's: the host's latency table hears its ESP pongs; the stub has none)
        pass


class RaisingSensor:
    def close(self):
        raise RuntimeError("camera gone")


def test_close_stops_the_machine_when_the_sensor_close_raises():
    m = StubMachine()
    s = Session(m, IDENTITY, Clock(), EventLog())
    s.runner.sensor = RaisingSensor()
    with pytest.raises(RuntimeError, match="camera gone"):
        s.close(stop=True)
    assert m.closed and m.stop_on_close is True


def test_open_closes_the_machine_when_a_step_after_it_opened_fails(monkeypatch):
    m = StubMachine()
    monkeypatch.setattr(machsel, "open_machine", lambda *a, **k: (m, None))
    monkeypatch.setattr(machsel, "gate", lambda *a, **k: IDENTITY)

    def calibration_unreadable(*a, **k):
        raise RuntimeError("calibration unreadable")

    monkeypatch.setattr(realsession.Applied, "load", staticmethod(calibration_unreadable))

    with pytest.raises(RuntimeError, match="calibration unreadable"):
        Session.open(machsel.MachineSpec("sim"), prepare=False)
    assert m.closed and m.stop_on_close is True
