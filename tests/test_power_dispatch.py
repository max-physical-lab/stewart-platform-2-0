"""Power admission and dispatch on the platform."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any

import numpy as np
import pytest

from kin.crank import ZERO
from host.served.realsession import ON_SETTLE_S, Session
from hwc.serve.refused import Refused
from hwc.serve.machine.modes import Hold
from host.link.calmodel import IDENTITY
from hwc.motor.clock import Clock
from hwc.motor.eventlog import EventLog
from hwc.motor.linkvocab import Status
from host.base.machines import QOK_ALL
from tests.livestub import runner_stub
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
        t=0.0,
        enc=None,
        cal=None,
        lost=lost,
        reads=lambda t, z: reads,
        mode=Hold(ZERO, label="script"),
        ticks=(),
        setpoint=np.zeros(6),
        asked=[],
    )


def platform(machine, h) -> Any:
    s: Any = Session(
        machine, IDENTITY, Clock(), EventLog()
    )  # (its own constructor: a field it adds is there; the machine and host are the test's)
    s.host, s.waiting = h, None
    s.runner = runner_stub(host=h)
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
