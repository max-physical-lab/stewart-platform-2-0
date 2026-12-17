"""host/safety/recover.py on a stub machine (no emulator, no link): the ladder releases (a driven leg too: release is safe at any pose, #747),
reboots only the legs without an angle, and says why when a leg stays silent (the drive supply is absent)."""

import numpy as np
import pytest

from host.link import wire
from host.safety import recover
from host.base.refused import Refused
from host.cranklevel.rigengine import Engine
from host.base.linkvocab import Status
from tests.manualclock import ManualClock
from tests.machinestub import MachineStub


class Machine(MachineStub):
    """A G474 whose drive supply just came back: fault, no angle; `reboot <leg>` gives that leg its angle (unless `silent`; refused while its drive
    holds), release lets every drive go and ends in off."""

    def __init__(self, qok=0, drives=("off",) * 6, state="fault", silent=()):
        super().__init__()
        self.qok, self.drives, self.state, self.silent, self.calls = qok, drives, state, set(silent), []

    def status(self):
        return Status(np.zeros(6), np.zeros(6), self.state, self.drives, "legs [3]: no reply 3× 150 ms")

    def power(self, action, leg: int | None = 0):
        self.calls.append((action, leg))
        if action == "reboot":
            assert leg is not None
            if self.drives[leg] != "off":
                raise ValueError("the drive is enabled")
            if self.qok >> leg & 1:
                raise ValueError("crank angle known")
            if leg not in self.silent:
                self.qok |= 1 << leg
        elif action == "release":
            if self.state == "off":  # (fw_power.c release_from: on, stopped, fault)
                raise ValueError("release: not while off")
            self.state, self.drives = "off", ("off",) * 6

    def send(self, *_):
        pass


def engine(m):
    e = Engine.__new__(Engine)  # the ladder needs the engine's fields, not its session
    e.m, e.clock, e.note, e.task, e.machine = m, ManualClock(), "", "idle", "stub"
    e.recovering = e.enabling = e.c_deg = e.ramp_deg = e.run = None
    e.zero_deg, e.snap = np.zeros(6), {}
    e.log = lambda *a: None
    e.th_now = lambda: np.full(6, 16.0)
    return e


def _step(e):
    """The off-state tick alone (this engine is a partial one: no stats fields; the ladder is what is under test)."""
    t = e.clock.now()
    e.m.send(e._tick_off(t, e.m.status(), np.zeros(6)), t)


def run(e, until=40.0):
    """The engine's own off-state tick, every 0.5 link s (its release loop and the ladder's rungs are what is under test)."""
    while e.clock.t < until and e.recovering:
        e.clock.t += 0.5
        _step(e)


def test_legs_without_an_angle_are_rebooted_then_released_to_off():
    m = Machine(qok=0b000111)  # legs 0-2 still know theirs
    e = engine(m)
    recover.begin(e)
    run(e)
    assert [c for c in m.calls if c[0] == "reboot"] == [
        ("reboot", 3),
        ("reboot", 4),
        ("reboot", 5),
    ]  # only the ones that lost it
    assert m.state == "off" and m.qok == wire.QOK_ALL
    assert e.note.startswith("recovered: off") and e.recovering is None


def test_a_drive_that_holds_torque_is_released_not_refused():
    m = Machine(qok=0b111110, drives=("on",) + ("off",) * 5)  # leg 0 holds torque and has no angle
    e = engine(m)
    recover.begin(e)
    run(e)
    assert m.calls[0] == ("release", 0) and ("reboot", 0) in m.calls
    assert m.state == "off" and m.qok == wire.QOK_ALL and e.note.startswith("recovered: off")


@pytest.mark.parametrize("qok", [0b111110, wire.QOK_ALL])
def test_off_with_a_drive_still_on_is_not_recovered_and_names_the_way_out(qok):
    """#761: `off` while leg 0 holds: the release is tried, nothing says `recovered`, and the note names the supply switch, not the wiring."""
    m = Machine(qok=qok, drives=("on",) + ("off",) * 5, state="off")
    e = engine(m)
    recover.begin(e)
    run(e, until=60.0)
    assert ("release", 0) in m.calls and e.recovering is None
    assert "legs [0] still hold torque" in e.note and "power motor off" in e.note and "wiring" not in e.note


def test_a_drive_still_letting_go_after_the_release_is_waited_for():
    m = Machine(qok=wire.QOK_ALL, drives=("on",) * 6, state="off")  # (the ms between a release and the drives' F3 0)
    e = engine(m)
    recover.begin(e)
    run(e, until=1.0)
    assert e.recovering is not None
    m.drives = ("off",) * 6
    run(e)
    assert e.note.startswith("recovered: off")


def test_silent_legs_end_in_a_failure_that_names_them_and_the_supply():
    m = Machine(qok=0, silent=(3,))
    e = engine(m)
    recover.begin(e)
    run(e, until=60.0)
    assert e.note.startswith("recover failed") and "legs [3]" in e.note and "supply" in e.note
    assert e.recovering is None and m.state == "off"


def test_an_off_machine_with_every_angle_has_nothing_to_recover():
    m = Machine(qok=wire.QOK_ALL, state="off")
    e = engine(m)
    with pytest.raises(Refused, match="nothing to recover"):
        recover.begin(e)
    assert m.calls == []


@pytest.mark.parametrize("state", ["on", "enabling", "stopped"])
def test_it_is_for_fault_or_off_only(state):
    m = Machine(state=state)
    e = engine(m)
    with pytest.raises(Refused, match="recover is for fault or off"):
        recover.begin(e)
    assert m.calls == []
