"""The host's tick thread under the thread guard (host/served/realrun.py, host/base/threadguard.py): a death in its setup or of a BaseException
sets `failed` and tells the drives stop, and a link reader that died ends the tick the same way."""

import threading
from typing import Any, cast

import pytest

from host.link.linkio import Clock
from host.served import realrun
from host.served.realrun import RealRunner
from tests.machinestub import MachineStub


class Boom(BaseException):
    """Not an Exception: the guard must catch it too."""


class StubMachine(MachineStub):
    def __init__(self):
        super().__init__()
        self.powered: list[str] = []
        self.reader_failed: str | None = None

    def power(self, action, leg=None):
        self.powered.append(action)


@pytest.fixture(autouse=True)
def quiet_thread_hook(monkeypatch):
    """The guard re-raises, so the dying thread's hook would print its traceback into the test output."""
    monkeypatch.setattr(threading, "excepthook", lambda args: None)


def _run_until_dead(runner: RealRunner) -> None:
    runner.start()
    assert runner.thread is not None
    runner.thread.join(2.0)
    assert not runner.thread.is_alive()


def test_a_tick_thread_that_dies_in_its_setup_sets_failed_and_tells_the_drives_stop(monkeypatch):
    def setup_breaks() -> None:
        raise RuntimeError("setup broke")

    monkeypatch.setattr(realrun, "tick_thread_qos", setup_breaks)
    m = StubMachine()
    r = RealRunner(cast(Any, None), cast(Any, m), Clock())
    _run_until_dead(r)
    assert r.failed == "RuntimeError: setup broke"
    assert m.powered == ["stop"]


def test_a_tick_thread_that_dies_of_a_base_exception_sets_failed_and_tells_the_drives_stop(monkeypatch):
    def setup_breaks() -> None:
        raise Boom("not an Exception")

    monkeypatch.setattr(realrun, "tick_thread_qos", setup_breaks)
    m = StubMachine()
    r = RealRunner(cast(Any, None), cast(Any, m), Clock())
    _run_until_dead(r)
    assert r.failed == "Boom: not an Exception"
    assert m.powered == ["stop"]


def test_a_link_reader_that_died_ends_the_tick_with_the_drives_told_stop():
    m = StubMachine()
    m.reader_failed = "the link reader thread died: Boom: gone"
    r = RealRunner(cast(Any, None), cast(Any, m), Clock())
    _run_until_dead(r)
    assert r.failed == "RuntimeError: the link reader thread died: Boom: gone"
    assert m.powered == ["stop"]
