"""The bring-up console's safety (host/realsession.py): `release` is refused whenever the platform's pose is not known to be level, SIGTERM and
SIGHUP run close() (which stops the drives). The host is the real one (IK/FK from rig.json); the machine is a stub."""

import io
import os
import signal
import threading
import time

import numpy as np
import pytest

from host import machsel, realconsole, realsession
from host.calib import IDENTITY
from host.linkio import Clock, EventLog
from host.machine import Status
from host.realsession import RELEASE_TILT, Session


class StubMachine:
    lost = None

    def __init__(self):
        self.powered, self.closed, self.stop_on_close = [], False, None

    def status(self):
        return Status(np.zeros(6), np.zeros(6), "on", ("on",) * 6, None, False, 0.0, 0.0)

    def power(self, action, leg=None, force=False):
        self.powered.append(action if leg is None else (action, leg))
        self.calls = [*getattr(self, "calls", []), (action, leg, force)]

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
        s.power("release")  # no reads: measured() would say ZERO, which is level: a lie
    _read(s, [0, 0, 0, 0, 0, 0], age=1.0)
    with pytest.raises(ValueError, match="ms old"):
        s.power("release")
    _read(s, [0, 0, 0, RELEASE_TILT + 4, 0, 0])
    with pytest.raises(ValueError, match="tilted"):
        s.power("release")
    m.lost = "no status for 80 ms"  # the link is down: the last pose is not now
    _read(s, [0, 0, 0, 0, 0, 0])
    with pytest.raises(ValueError, match="pose is unknown.*no status for 80 ms"):
        s.power("release")
    m.lost = None
    s.host.lost = "legs 1 are folded"
    with pytest.raises(ValueError, match="pose is unknown.*folded"):
        s.power("release")
    assert m.powered == []
    s.power("release", force=True)  # an operator with a hand on the plate
    assert m.powered == ["release"]
    s.host.lost = None
    _read(s, [0, 0, 0, 0, 0, 0])
    s.power("release")  # level, known, fresh: released
    assert m.powered == ["release", "release"]


def test_sigterm_and_sighup_run_close_which_stops_the_drives(monkeypatch):
    for sig in (signal.SIGTERM, signal.SIGHUP):
        orig = signal.getsignal(sig)
        m = StubMachine()
        sess = Session(m, IDENTITY, Clock(), EventLog())
        sess.runner.start()
        monkeypatch.setattr(Session, "open", classmethod(lambda cls, *a, sess=sess, **k: sess))
        r, w = os.pipe()  # a console with nothing to read: blocked, as at a quiet terminal
        monkeypatch.setattr("sys.stdin", os.fdopen(r))
        threading.Timer(0.3, os.kill, (os.getpid(), sig)).start()
        t0 = time.monotonic()
        out = realsession.serve(machsel.MachineSpec("emu"))
        os.close(w)
        assert m.closed and m.stop_on_close is True and out and signal.Signals(sig).name in out
        assert time.monotonic() - t0 < 5 and sess.runner.thread is not None and not sess.runner.thread.is_alive()
        assert signal.getsignal(sig) == orig  # (restored)


def test_a_signal_handler_is_installed_only_for_the_session_and_restored():
    before = {s: signal.getsignal(s) for s in (signal.SIGTERM, signal.SIGHUP)}
    handlers = realconsole.terminating()
    assert all(signal.getsignal(s) is not before[s] for s in before)
    for s, h in handlers.items():
        signal.signal(s, h)
    assert {s: signal.getsignal(s) for s in before} == before


def test_force_is_the_release_guards_alone_and_a_leg_reaches_the_machine(session):
    s, m = session, session.machine
    m.powered.clear()
    with pytest.raises(ValueError, match="force overrides the release guard only"):
        s.power("enable", force=True)  # (it used to be silently ignored)
    s.power("reboot", leg=3)
    assert m.powered == [("reboot", 3)] and m.calls[-1] == ("reboot", 3, False)
    s.power("release", force=True)
    assert m.calls[-1] == ("release", None, True)


def test_a_first_sigterm_that_lands_inside_close_does_not_skip_the_stop(monkeypatch):
    class Late(StubMachine):
        def close(self, stop=True):
            if not self.closed:
                self.closed = True
                raise realconsole.Terminated("SIGTERM")  # (the handler fires once; here it lands in close, before the stop)
            self.stop_on_close = stop

    m = Late()
    sess = Session(m, IDENTITY, Clock(), EventLog())
    sess.runner.start()
    monkeypatch.setattr(Session, "open", classmethod(lambda cls, *a, **k: sess))
    r, w = os.pipe()
    monkeypatch.setattr("sys.stdin", os.fdopen(r))
    os.close(w)  # (EOF: the console ends by itself and close() runs)
    realsession.serve(machsel.MachineSpec("emu"))
    assert m.stop_on_close is True


def test_the_console_takes_power_reboot_with_a_leg_and_refuses_it_without(monkeypatch, capsys):
    m = StubMachine()
    s = Session(m, IDENTITY, Clock(), EventLog())
    monkeypatch.setattr("sys.stdin", io.StringIO("power reboot 3\npower reboot\npower reboot x\nquit\n"))
    realconsole.console(s)
    out = capsys.readouterr().out
    assert m.powered == [("reboot", 3)] and "reboot 3: sent" in out and out.count("refused") + out.count("?") == 2
