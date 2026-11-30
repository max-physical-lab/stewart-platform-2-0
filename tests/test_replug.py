"""A pulled cable (13 §A7, 1.0 lessons): a connected real:sn: session whose link is down AND whose port is gone is taken down to absent,
and the device is looked for again. When it is back under another /dev/cu.*, the session is adopted and held: the frames go no_device,
then connected, and nothing resumes by itself. A link down while the port is still there stays link_down (the machine's own reconnect).
Pure: the ports and the open are fakes."""

from __future__ import annotations

from types import SimpleNamespace
from typing import Any, cast

from host import machsel
from host.served import realframe
from host.link import relink as relink_mod
from host.served.reallive import RealLive
from host.served.realsession import Session


class FakeMachine:
    def __init__(self, lost=None):
        self.lost = lost
        self.closed = []

    def close(self, stop: bool = True):
        self.closed.append(stop)


def connected_live(machine: FakeMachine, closed: list):
    session = SimpleNamespace(machine=machine, close=lambda stop=True: closed.append(("old", stop)))
    spec = machsel.MachineSpec("real", "/dev/cu.usbmodem11301", "D6B0C1")
    return RealLive(cast(Any, session), spec, {}, lambda m: None, None, 1.0)


def link(live) -> str:
    return realframe.machine(live.spec, live.session.machine.lost, absent=live.absent)["link"]


def test_a_pulled_cable_goes_no_device_and_the_replugged_device_is_adopted_and_held(monkeypatch):
    closed: list = []
    live = connected_live(FakeMachine(), closed)
    unplug = relink_mod.Unplug(live)
    held: list = []
    monkeypatch.setattr(RealLive, "hold", lambda self, why=None, keep_label=False: held.append(why))
    assert link(live) == "connected"

    # the link drops, the port is still there (a silent drive): link_down, and nothing is taken down
    live.session.machine.lost = "no status for 300 ms"
    monkeypatch.setattr(relink_mod.machsel, "resolve", lambda spec, ports=None: spec)
    assert unplug.check() is False and link(live) == "link_down"

    # the cable is pulled: the port is gone: the session goes absent, the old one is closed (drives told stop), a relink is made
    def gone(spec, ports=None):
        raise machsel.NoDevice("no USB device with serial 'D6B0C1' is plugged in")

    monkeypatch.setattr(relink_mod.machsel, "resolve", gone)
    started: list = []
    monkeypatch.setattr(relink_mod.Relink, "start", lambda self: started.append(self))
    assert unplug.check() is True
    assert live.absent and link(live) == "no_device"
    assert closed == [("old", True)]
    relinks = [c for c in live.companions if isinstance(c, relink_mod.Relink)]
    assert len(relinks) == 1

    # replugged under another path: the relink takes it over and holds it; the frames say connected
    monkeypatch.setattr(relink_mod, "BACKOFF", (0.01, 0.02))
    monkeypatch.setattr(relink_mod.machsel, "resolve", lambda spec, ports=None: machsel.MachineSpec("real", "/dev/cu.usbmodem9", "D6B0C1"))
    fresh = SimpleNamespace(machine=FakeMachine(), close=lambda stop=True: None)
    monkeypatch.setattr(Session, "open", classmethod(lambda cls, spec, scale=1.0, **kw: fresh))
    monkeypatch.setattr(relink_mod.owner, "claim", lambda device, label: None)
    relinks[0]._run()
    assert live.session is fresh and live.spec.device == "/dev/cu.usbmodem9"
    assert link(live) == "connected"
    assert held and "held" in held[-1]  # held: nothing moves until a page releases and enables
