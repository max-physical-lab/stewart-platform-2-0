"""A pulled cable: a connected real:sn: session whose link is down AND whose port is gone is taken down to absent,
and the device is looked for again. When it is back under another /dev/cu.*, the session is adopted and held: the frames go no_device,
then connected, and nothing resumes by itself. A link down while the port is still there stays link_down (the machine's own reconnect).
Pure: the ports and the open are fakes."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from types import SimpleNamespace
from typing import Any, cast

import pytest

from core import owner, paths
from host.session import machsel
from host.link import calmodel
from host.cal.calstore import CalStore
from host.served import realframe
from host.served import relink as relink_mod
from host.served.reallive import RealLive
from host.served.realsession import Session
from tests.calfixtures import seed_cal
from tests.machinestub import MachineStub

GOOD = {
    "version": 1,
    "legmap": [2, 1, 3, 4, 5, 6],
    "sign": [1, -1, 1, -1, 1, -1],
    "turns": [0, 1, -2, 0, 0, 3],
    "zero": [0.01, -0.02, 0.0, 0.003, 0.0, -0.1],
    "current_ma": [1000] * 6,
    "meta": {"by": "test"},
}


@pytest.fixture(autouse=True)
def state(tmp_path, monkeypatch):
    """The owner note and the calibration live in a temp state dir: nothing lands in the checkout (CalStore's lock sits beside the file)."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))


class FakeMachine(MachineStub):
    def __init__(self, lost=None):
        super().__init__()
        self.lost = lost
        self.closed = []

    def close(self, stop: bool = True):
        self.closed.append(stop)


def connected_live(machine: FakeMachine, closed: list):
    session = SimpleNamespace(
        log=SimpleNamespace(add=lambda *a, **k: None),
        host=None,
        machine=machine,
        close=lambda stop=True: closed.append(("old", stop)),
    )
    spec = machsel.MachineSpec("real", "/dev/cu.usbmodem11301", "D6B0C1")
    return RealLive(cast(Any, session), spec, {}, lambda m: None, None, 1.0)


def link(live) -> str:
    return realframe.machine(live.spec, live.session.machine.lost, absent=live.absent)["link"]


def resolves_to(device: str):
    """machsel.resolve as it is in use: a serial resolves to the port it is on (the held one while it is still there)."""
    return lambda spec, ports=None: machsel.MachineSpec(spec.kind, device, spec.serial)


def test_a_pulled_cable_goes_no_device_and_the_replugged_device_is_adopted_and_held(monkeypatch):
    closed: list = []
    live = connected_live(FakeMachine(), closed)
    unplug = relink_mod.Unplug(live)
    held: list = []
    monkeypatch.setattr(RealLive, "hold", lambda self, why=None, label="idle": held.append(why))
    assert link(live) == "connected"

    # the link drops, the port is still there (a silent drive): link_down, and nothing is taken down
    live.session.machine.lost = "no status for 300 ms"
    monkeypatch.setattr(relink_mod.machsel, "resolve", resolves_to("/dev/cu.usbmodem11301"))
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
    monkeypatch.setattr(relink_mod, "LOOK", 0.01)
    monkeypatch.setattr(
        relink_mod.machsel,
        "resolve",
        lambda spec, ports=None: machsel.MachineSpec("real", "/dev/cu.usbmodem9", "D6B0C1"),
    )
    fresh = SimpleNamespace(
        log=SimpleNamespace(add=lambda *a, **k: None), host=None, machine=FakeMachine(), close=lambda stop=True: None
    )
    monkeypatch.setattr(Session, "open", classmethod(lambda cls, spec, scale=1.0, **kw: fresh))
    monkeypatch.setattr(relink_mod.owner, "claim", lambda device, label, *a: None)
    relinks[0].run()
    assert live.session is fresh and live.spec.device == "/dev/cu.usbmodem9"
    assert link(live) == "connected"
    assert held and "held" in held[-1]  # held: nothing moves until a page releases and enables


def _calcli_trim_discard(path) -> subprocess.CompletedProcess:
    """calcli as an operator's shell runs it: a process of its own (not this one, whose note would be allowed)."""
    return subprocess.run(
        [sys.executable, "-m", "host.tools.calcli", "--path", str(path), "trim-discard", "--by", "agent"],
        cwd=paths.ROOT,
        capture_output=True,
        text=True,
        timeout=120,
        env={**os.environ},
    )


def test_a_demoted_hub_lets_the_port_go_so_a_calibration_write_passes(tmp_path, monkeypatch):
    """The unplug takes the session down and the note goes with it: while the hub holds the port a calibration write from another process is
    refused; after the demote, the same write passes (a note left behind would refuse it until the device came back)."""
    path = tmp_path / "cal.json"
    seed_cal(calmodel.validate(GOOD), path)  # rev 1
    CalStore(path).update("host:trim", "a trim waits", lambda d: d.update(trim_pending={"legs": [0]}))  # rev 2
    closed: list = []
    live = connected_live(FakeMachine(), closed)
    live.port.serial_token = CalStore(path).claim_serial(
        "/dev/cu.usbmodem11301", "host.server real:D6B0C1"
    )  # the hub's claim, as realbuild makes it
    assert _calcli_trim_discard(path).returncode == 2  # held while connected
    assert owner.read() is not None and CalStore(path).held_path().exists()

    live.session.machine.lost = "no status for 300 ms"
    monkeypatch.setattr(relink_mod.machsel, "resolve", resolves_to("/dev/cu.usbmodem11301"))
    assert relink_mod.Unplug(live).check() is False  # link down, port still there: nothing taken down

    def gone(spec, ports=None):
        raise machsel.NoDevice("no USB device with serial 'D6B0C1' is plugged in")

    monkeypatch.setattr(relink_mod.machsel, "resolve", gone)
    monkeypatch.setattr(relink_mod.Relink, "start", lambda self: None)  # (the retry is not run here)
    assert relink_mod.Unplug(live).check() is True and live.absent
    assert closed == [("old", True)]
    assert (
        owner.read() is None and not CalStore(path).held_path().exists()
    )  # the note and the marker went with the session

    done = _calcli_trim_discard(path)
    assert done.returncode == 0, done.stderr  # the write passes while absent
    assert "trim_pending" not in CalStore(path).read()
    assert json.loads(path.read_text(encoding="utf-8"))["rev"] == 3


def test_a_stop_during_the_open_closes_the_session_and_lets_the_port_go(tmp_path, monkeypatch):
    """stop() arriving while a try is inside its open: the session it opened is closed, not adopted, and the claim goes."""
    path = tmp_path / "cal.json"
    seed_cal(calmodel.validate(GOOD), path)  # rev 1
    closed: list = []
    live = connected_live(FakeMachine(), closed)
    relink = relink_mod.Relink(live, live.spec, first=0.0)
    fresh = SimpleNamespace(
        log=SimpleNamespace(add=lambda *a, **k: None),
        host=None,
        machine=FakeMachine(),
        close=lambda stop=True: closed.append(("fresh", stop)),
    )

    def open_then_stop(cls, spec, *a, **kw):
        relink.halt.set()  # stop() arrives during the open
        return fresh

    monkeypatch.setattr(Session, "open", classmethod(open_then_stop))
    monkeypatch.setattr(
        relink_mod.machsel,
        "resolve",
        lambda spec, ports=None: machsel.MachineSpec("real", "/dev/cu.usbmodem9", "D6B0C1"),
    )
    relink.run()
    assert closed == [("fresh", True)]  # closed
    assert live.session is not fresh and live.spec.device == "/dev/cu.usbmodem11301"  # not adopted
    assert owner.read() is None and not CalStore(path).held_path().exists()  # the claim went


def test_a_link_down_whose_serial_resolves_to_another_port_is_taken_down_as_a_missing_device(monkeypatch):
    """#532: the G474 re-enumerated under another /dev/cu.* while its link was down. The serial still resolves (to the new port), so an
    existence check kept the session on the old, gone port and the link retried it forever. A serial on another port than the session holds is
    the same as a missing one: the session goes absent, the old one is closed and the relink takes the device by its serial."""
    closed: list = []
    live = connected_live(FakeMachine(), closed)  # holds /dev/cu.usbmodem11301
    live.session.machine.lost = "no status for 59 ms"
    monkeypatch.setattr(
        relink_mod.machsel,
        "resolve",
        lambda spec, ports=None: machsel.MachineSpec("real", "/dev/cu.usbmodem9", "D6B0C1"),
    )
    monkeypatch.setattr(relink_mod.Relink, "start", lambda self: None)  # (the retry is not run here)
    assert relink_mod.Unplug(live).check() is True
    assert live.absent and link(live) == "no_device"
    assert "/dev/cu.usbmodem9" in live.session.machine.lost  # the reason names the port the serial is on
    assert closed == [("old", True)]
    assert [c for c in live.companions if isinstance(c, relink_mod.Relink)]  # the relink takes it from here
