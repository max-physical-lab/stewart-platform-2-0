"""open_session and Session.close (host/served/realsession.py) when a step fails: the machine is let go in every case, and close() still
stops the machine when the steps before it raise. The machine is a stub; open() gets a stub for its link."""

import errno
import os
from types import SimpleNamespace
from typing import Any, cast

import numpy as np
import pytest

from host.served import sessionopen
from host.link.calmodel import IDENTITY
from host.base.clock import Clock
from host.base.eventlog import EventLog
from host.base.linkvocab import Status
from host.served import realtwin
from host.served.realsession import Session
from host.session import machsel
from tests.machinestub import MachineStub


class StubMachine(MachineStub):
    def __init__(self):
        super().__init__()
        self.closed, self.stop_on_close = False, None

    def status(self):
        return Status(np.zeros(6), np.zeros(6), "on", ("on",) * 6, None, False, 0.0, 0.0)

    def close(self, stop=True):
        self.closed, self.stop_on_close = True, stop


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


def test_close_writes_the_rest_of_released_drives_before_the_keeper_stops():
    """#940: a hub closed a second after a release left the reference mid-sag (leg 1 8.2 deg off at the next boot): the keeper flushes first."""
    calls = []

    class Keeper:
        def flush(self):
            calls.append("flush")

        def stop(self):
            calls.append("stop")

    s = Session(StubMachine(), IDENTITY, Clock(), EventLog())
    cast(Any, s).keeper = Keeper()  # (a stand-in with the two calls close() makes)
    s.close(stop=True)
    assert calls == ["flush", "stop"]


def test_open_closes_the_machine_when_a_step_after_it_opened_fails(monkeypatch):
    m = StubMachine()
    monkeypatch.setattr(machsel, "open_machine", lambda *a, **k: (m, None))
    monkeypatch.setattr(machsel, "gate", lambda *a, **k: IDENTITY)

    def calibration_unreadable(*a, **k):
        raise RuntimeError("calibration unreadable")

    monkeypatch.setattr(sessionopen.Applied, "load", staticmethod(calibration_unreadable))

    with pytest.raises(RuntimeError, match="calibration unreadable"):
        sessionopen.open_session(machsel.MachineSpec("sim"), prepare=False)
    assert m.closed and m.stop_on_close is True


# ---- a failed open undoes what it built (#398: each failed try of a hub with no motor power left its twin's wall process, its log, its
# clock file and its camera pipe to the garbage collector) ----


class StubSafety:
    def __init__(self):
        self.closed = 0

    def close(self):
        self.closed += 1


@pytest.fixture
def built(monkeypatch):
    """Open's parts, recorded: the twin's Safety (a stub), the shared clock's file and the camera pipe's two ends and their original identities."""
    seen: dict = {"safety": StubSafety(), "clock": [], "pipe": []}
    monkeypatch.setattr(realtwin, "twin_of", lambda ball: (None, seen["safety"]))
    monkeypatch.setattr(machsel, "gate", lambda *a, **k: IDENTITY)
    real_shared = sessionopen.shared_clock

    def shared():
        seen["clock"].append(real_shared())
        return seen["clock"][-1]

    monkeypatch.setattr(sessionopen, "shared_clock", shared)
    real_pipe = sessionopen.os.pipe

    def pipe():
        r, w = real_pipe()
        seen["pipe"].append((r, os.fstat(r), w, os.fstat(w)))
        return r, w

    monkeypatch.setattr(sessionopen.os, "pipe", pipe)
    return seen


def _still_open(fd: int, original: os.stat_result) -> bool:
    try:
        return os.path.samestat(os.fstat(fd), original)
    except OSError as err:
        if err.errno != errno.EBADF:
            raise
        return False


def _assert_pipe_closed(pipe):
    read, read_stat, write, write_stat = pipe
    assert not _still_open(read, read_stat), "camera pipe read end was left open"
    assert not _still_open(write, write_stat), "camera pipe write end was left open"


def test_the_pipe_check_distinguishes_a_reused_descriptor(tmp_path):
    read, write = os.pipe()
    try:
        original = os.fstat(read)
        assert _still_open(read, original)
        with (tmp_path / "other").open("wb") as other:
            os.dup2(other.fileno(), read)
            assert os.path.samestat(os.fstat(read), os.fstat(other.fileno()))
            assert not _still_open(read, original)
    finally:
        os.close(read)
        os.close(write)


def test_a_machine_that_fails_to_open_leaves_no_part_behind(monkeypatch, built):
    from host.base.linkvocab import LinkError

    def port_held(*a, **k):
        raise LinkError("already open in another process")

    monkeypatch.setattr(machsel, "open_machine", port_held)
    with pytest.raises(LinkError, match="already open"):
        sessionopen.open_session(machsel.MachineSpec("emu"), camera="emu")

    assert built["safety"].closed == 1  # the twin's wall process
    assert built["clock"] and not os.path.exists(built["clock"][0])  # the shared clock's file
    _assert_pipe_closed(built["pipe"][0])


def test_a_failure_after_the_session_is_built_closes_it_once(monkeypatch, built):
    m = StubMachine()
    monkeypatch.setattr(machsel, "open_machine", lambda *a, **k: (m, None))

    def calibration_unreadable(*a, **k):
        raise RuntimeError("calibration unreadable")

    monkeypatch.setattr(sessionopen.Applied, "load", staticmethod(calibration_unreadable))
    with pytest.raises(RuntimeError, match="calibration unreadable"):
        sessionopen.open_session(machsel.MachineSpec("emu"), camera="emu")

    assert m.closed and built["safety"].closed == 1  # by the session's close, once (not again by the open's own undo)
    assert not os.path.exists(built["clock"][0])
    _assert_pipe_closed(built["pipe"][0])  # the sensor never took the pipe: the open closes it


@pytest.mark.parametrize("scale", [0.0, -1.0])
def test_a_scale_the_clock_refuses_leaves_no_clock_file(built, scale):

    with pytest.raises(ValueError, match="clock scale"):
        sessionopen.open_session(machsel.MachineSpec("emu"), scale=scale)
    assert built["clock"] and not os.path.exists(built["clock"][0])


def test_a_log_that_cannot_be_created_leaves_no_clock_file(tmp_path, built):
    (tmp_path / "file").write_text("")  # (a file where the log's directory would be: the log's first part fails)

    with pytest.raises(OSError):
        sessionopen.open_session(machsel.MachineSpec("emu"), log_path=str(tmp_path / "file" / "log.jsonl"))
    assert built["clock"] and not os.path.exists(built["clock"][0])


@pytest.mark.parametrize(
    "error", [OSError, AssertionError]
)  # (any type an undo raises: the open's failure is the one seen)
def test_an_undo_that_raises_masks_neither_the_failure_nor_the_other_undos(monkeypatch, built, error):
    class BrokenClose(StubMachine):
        def close(self, stop=True):
            super().close(stop)
            raise error("the port is gone")

    m = BrokenClose()
    monkeypatch.setattr(machsel, "open_machine", lambda *a, **k: (m, None))

    def calibration_unreadable(*a, **k):
        raise RuntimeError("calibration unreadable")

    monkeypatch.setattr(sessionopen.Applied, "load", staticmethod(calibration_unreadable))
    with pytest.raises(RuntimeError, match="calibration unreadable"):  # the open's own failure, not the close's OSError
        sessionopen.open_session(machsel.MachineSpec("emu"), camera="emu")
    assert m.closed
    _assert_pipe_closed(built["pipe"][0])


def test_an_emulator_whose_machine_cannot_be_built_is_closed(monkeypatch):
    """machsel.open_machine: from the emulator's launch on, a machine that fails to build (not only to open) leaves no emulator process."""
    from types import SimpleNamespace

    closed = []
    monkeypatch.setattr(
        machsel,
        "launch",
        lambda **k: SimpleNamespace(device="/dev/null", calib=IDENTITY, close=lambda: closed.append(1)),
    )

    def unbuildable(*a, **k):
        raise TypeError("bad link arguments")

    # the daemon machine (host/session/machsel.py _open_link: RtMachine, the only runner since #1303)
    monkeypatch.setattr(machsel, "RtMachine", unbuildable)
    with pytest.raises(TypeError, match="bad link"):
        machsel.open_machine(machsel.MachineSpec("emu"), IDENTITY, Clock())
    assert closed == [1]


@pytest.mark.parametrize(("held", "left"), [(None, set()), ("cal_pending: x", {7})])
def test_a_real_open_forgets_the_journals_crcs_only_when_nothing_holds_enable(monkeypatch, held, left):
    machine = SimpleNamespace(hold_enable=held, adoptable=frozenset({7}), close=lambda: None)

    class Built(Exception):
        pass

    def built(*_a):
        raise Built

    monkeypatch.setattr(sessionopen, "rig_of", lambda: None)
    monkeypatch.setattr(sessionopen.machsel, "resolve", lambda spec: spec)
    monkeypatch.setattr(sessionopen.machsel, "gate", lambda *a, **k: SimpleNamespace(rev=1))
    monkeypatch.setattr(sessionopen.machsel, "open_machine", lambda *a: (machine, None))
    monkeypatch.setattr(sessionopen.reconcile, "journal_crcs", lambda *a: frozenset({7}))
    monkeypatch.setattr(sessionopen.reconcile, "reconcile", lambda m, store, calib, log: calib)
    monkeypatch.setattr(sessionopen.zerocheck, "restore_flags", lambda *a: None)
    monkeypatch.setattr(sessionopen, "Session", built)
    with pytest.raises(Built):
        sessionopen.open_session(machsel.MachineSpec("real", "/dev/null"), prepare=False)
    assert machine.adoptable == left
