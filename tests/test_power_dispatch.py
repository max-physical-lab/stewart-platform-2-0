"""The power verb's backends on the real machine: the platform (host/served/realsession.py Session.drive_power) and the crank-level rig (host/cranklevel/rigverbs.py
power) both take the one rule set (host/safety/powerrules.py) before any action, so a refusal never reaches the machine, and an accepted action
reaches its backend. Stubs only: no link, no emulator."""

from __future__ import annotations

import threading
from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from host.cranklevel import rigverbs
from host.served.realsession import ON_SETTLE_S, Session
from host.base.refused import Refused
from host.session.host import Hold
from host.cranklevel.rigengine import Engine
from host.link.calmodel import IDENTITY
from host.base.clock import Clock
from host.base.eventlog import EventLog
from host.base.linkvocab import Status
from host.base.fwcfg import QOK_ALL
from tests.livestub import session_stub
from tests.machinestub import MachineStub


class Machine(MachineStub):
    def __init__(self, state="off", qok=QOK_ALL):
        super().__init__()
        self.st = Status(np.zeros(6), np.zeros(6), state, ("off",) * 6)
        self.qok, self.lost, self.hold_enable, self.calls = qok, None, None, []

    def status(self):
        return self.st

    def motor_supply(self):
        return True

    def power(self, action, leg=None):
        self.calls.append((action, leg))


def host(reads=None, lost=None):
    return SimpleNamespace(
        t=0.0, enc=None, lost=lost, reads=lambda t, z: reads, mode=Hold(label="script"), ticks=(), setpoint=np.zeros(6)
    )


def platform(machine, h) -> Any:
    s: Any = Session(
        machine, IDENTITY, Clock(), EventLog()
    )  # (its own constructor: a field it adds is there; the machine and host are the test's)
    s.host, s.waiting = h, None
    s.runner = SimpleNamespace(lock=threading.Lock(), failed=None)
    return s


def test_platform_treats_a_release_with_the_drives_off_as_done_and_tells_the_machine_nothing():
    m = Machine(state="off")
    s = platform(m, host(reads=None))  # (no encoder pose: not a reason, 12-01; the state is)
    s.drive_power("release")
    assert m.calls == []


def test_platform_refuses_an_enable_before_the_machine_is_told_when_the_state_forbids_it():
    m = Machine(state="booting")
    s = platform(m, host(reads=None))
    with pytest.raises(Refused) as e:
        s.drive_power("enable")
    assert e.value.code == "state_not_allowed" and m.calls == []


def test_platform_releases_once_the_rules_pass_and_holds_after():
    m = Machine(state="on")
    s = platform(m, host(reads=(np.zeros(6), np.zeros(6))))
    s.drive_power("release")
    assert (
        m.calls == [("release", None)] and s.mode == "idle"
    )  # (the host's mode is the idle hold the release left, its label the session's)


def test_platform_enable_goes_to_the_machine_only_when_the_pose_is_known():
    m = Machine(state="off")
    s = platform(m, host(reads=None, lost="link lost"))
    with pytest.raises(Refused) as e:
        s.drive_power("enable")
    assert e.value.code == "pose_unknown" and m.calls == []
    s = platform(Machine(state="off"), host(reads=None))
    s.drive_power("enable")
    assert s.machine.calls == [("enable", None)]


def test_a_platform_enable_written_stands_as_the_hosts_own_request_for_as_long_as_a_drive_waits_on_it():
    """#1500: the host counts the drives as energizing from its own Enable write (host/session/host.py enable_until), not only from the
    machine's word, which its newest STATUS may not say yet. A refused Enable wrote nothing: no request."""
    s = platform(Machine(state="off"), host(reads=None, lost="link lost"))
    with pytest.raises(Refused):
        s.drive_power("enable")
    assert not hasattr(s.host, "enable_until")
    s = platform(Machine(state="off"), host(reads=None))
    before = s.clock.now()
    s.drive_power("enable")
    assert before + ON_SETTLE_S <= s.host.enable_until <= s.clock.now() + ON_SETTLE_S


def test_platform_reboot_needs_a_leg_and_is_refused_on_a_running_machine():
    m = Machine(state="on")
    s = platform(m, host())
    with pytest.raises(Refused) as e:
        s.drive_power("reboot", leg=2)
    assert e.value.code == "state_not_allowed" and m.calls == []


def engine(machine_text="real:dev", state="off") -> tuple[Any, Machine]:
    calls = []
    m = Machine(state=state)

    def stop_state(why):  # (the Stop's state, taken under the lock; its I/O is a no-op here)
        calls.append(("stop", why))
        return lambda: None

    session = session_stub(
        machine=m, calib=SimpleNamespace(zero_error=np.zeros(6)), clock=SimpleNamespace(now=lambda: 0.0)
    )
    eng: Any = Engine(
        session, "", machine_text
    )  # the crank rig's own engine; the two calls below are what a test observes
    eng.calls = calls
    eng.begin_enable = lambda epoch=None: calls.append("begin_enable")
    eng.stop_state = stop_state
    return eng, m


def test_crank_enable_is_refused_by_the_rule_set_and_never_begun():
    eng, m = engine(state="on")
    with pytest.raises(Refused) as e:
        rigverbs.crank_power(eng, "enable")
    assert e.value.code == "state_not_allowed" and eng.calls == []


def test_crank_enable_begins_on_an_off_machine():
    eng, _ = engine(state="off")
    rigverbs.crank_power(eng, "enable")
    assert eng.calls == ["begin_enable"]


def test_crank_stop_is_never_refused_and_ends_the_engine_stop():
    eng, _ = engine(state="fault")
    rigverbs.crank_power(eng, "stop")
    assert eng.calls == [("stop", "operator (page)")]


def test_crank_reboot_needs_a_leg_by_the_rule_set_and_reaches_the_machine_when_it_has_one():
    eng, m = engine(state="off")
    with pytest.raises(Refused) as e:
        rigverbs.crank_power(eng, "reboot", None)
    assert e.value.code == "needs_leg" and m.calls == []
    rigverbs.crank_power(eng, "reboot", 3)
    assert m.calls == [("reboot", 3)]


def test_crank_release_with_the_drives_off_is_nothing_to_do():
    eng, m = engine(state="off")
    rigverbs.crank_power(eng, "release")
    assert eng.calls == []
