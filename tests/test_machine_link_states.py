"""A hub whose G474 is not plugged in is still served: its session is absent (host/machine/absent.py), its frames say
`machine.link = "no_device"`, every motion and calibration verb refuses with the code `no_device`, and host/served/relink.py takes the device
over when it is plugged in (RealLive.adopt) and the frames go back to `connected`. Pure: the device, the port list and the open are fakes
(the emulator's pty is the device's test, after the stamp: tests/test_realdiag_emu.py's fixtures)."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from host.served import sessionopen
from host.session import hostframe, machsel
from host.served import realcmd, realframe
from host.served import relink as relink_mod
from host.machine.absent import AbsentMachine
from host.machine.machine import DiagRefused
from host.served.realsession import Session
from host.served.reallive import RealLive
from tests.livestub import LeaseStub


def absent_live(emitted: list):
    spec = machsel.parse("real:sn:D6B0C1")
    return RealLive(
        Session.absent("no USB device with serial 'D6B0C1' is plugged in"), spec, {}, emitted.append, LeaseStub(), 1.0
    )


def test_an_absent_machine_has_a_fault_that_says_why_and_refuses_every_drive_and_read():
    m = AbsentMachine("not plugged in")
    assert m.status().state == "fault" and "no device" in (m.status().fault or "")
    with pytest.raises(ValueError, match="no_device"):
        m.power("enable")
    with pytest.raises(DiagRefused) as e:
        m.diag(1.0)
    assert e.value.code == "no_link"


def test_an_absent_machines_link_counters_are_unknown_not_zero():
    """No device, no counters (RtMachine.stats before its first telemetry: None, never 0): the frames' host.link must not
    read as a spotless link that sent nothing and missed nothing."""
    m = AbsentMachine("not plugged in")
    assert m.stats and all(v is None for v in m.stats.values()), m.stats


def test_no_device_names_no_power_verb():
    """#684: while the hub opens the machine again every power verb is refused (no_device), so frame.power.next names none."""
    assert hostframe.next_steps(None, AbsentMachine("sim.reset: a new emulator is starting", "restarting"), "emu") == []


def test_the_frames_say_no_device_while_absent_and_connected_once_adopted():
    emitted: list = []
    live = absent_live(emitted)
    assert live.absent
    assert realframe.machine(live.spec, live.session.machine.lost, absent=live.absent)["link"] == "no_device"


def test_a_motion_or_calibration_verb_is_refused_with_no_device_while_absent():
    emitted: list = []
    live = absent_live(emitted)
    assert realcmd.admit(live, {"type": "move", "target": [0, 0, 0, 0, 0, 0]}, 1) is False
    assert any(m.get("type") == "refused" and m.get("code") == "no_device" for m in emitted), emitted


@pytest.mark.parametrize("action", ["stop", "release"])
def test_a_stop_or_a_release_is_refused_with_no_device_while_absent(action):
    """The one refusal a Stop meets on the hub (host/safety/powerrules.py): no G474, nothing to brake and nothing to release."""
    emitted: list = []
    assert realcmd.admit(absent_live(emitted), {"type": "power", "action": action}, 1) is False
    assert any(m.get("type") == "refused" and m.get("code") == "no_device" for m in emitted), emitted


def test_retries_until_the_device_is_there_and_takes_it_over(monkeypatch):
    emitted: list = []
    live = absent_live(emitted)
    monkeypatch.setattr(relink_mod, "LOOK", 0.01)
    tries = iter([machsel.NoDevice("still not plugged in"), machsel.NoDevice("still not plugged in")])

    def resolve(spec, ports=None):
        try:
            raise next(tries)
        except StopIteration:
            return machsel.MachineSpec("real", "/dev/cu.usbmodem9", "D6B0C1")

    fresh = SimpleNamespace(
        log=SimpleNamespace(add=lambda *a, **k: None),
        host=None,
        machine=SimpleNamespace(),
        close=lambda stop=True: None,
    )
    monkeypatch.setattr(machsel, "resolve", resolve)
    monkeypatch.setattr(sessionopen, "open_session", lambda spec, scale=1.0, **kw: fresh)
    monkeypatch.setattr(relink_mod.owner, "claim", lambda device, label, *a: None)
    monkeypatch.setattr(RealLive, "hold", lambda self, why=None, label="idle": None)  # (the fake session has no runner)
    r = relink_mod.Relink(live, live.spec)
    r.run()
    assert r.tries == 3
    assert live.session is fresh and live.spec.device == "/dev/cu.usbmodem9"
    assert not live.absent
    assert realframe.machine(live.spec, None, absent=live.absent)["link"] == "connected"
