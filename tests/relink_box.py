"""The relink-swap tests' shared fixtures: the seeded calibration, the fake session, a RealLive with no device, the port-marker check.
Used by tests/test_relink_swap.py and tests/test_relink_freeze.py."""

from __future__ import annotations

from typing import Any, cast


from core import owner
from host.session import machsel
from host.link import calmodel
from host.cal.calstore import CalStore
from host.served import relink as relink_mod
from host.served.reallive import RealLive
from host.served.realsession import Session
from tests.calfixtures import seed_cal
from tests.livestub import LeaseStub, session_stub

GOOD = {
    "version": 1,
    "legmap": [2, 1, 3, 4, 5, 6],
    "sign": [1, -1, 1, -1, 1, -1],
    "turns": [0, 1, -2, 0, 0, 3],
    "zero": [0.01, -0.02, 0.0, 0.003, 0.0, -0.1],
    "current_ma": [1000] * 6,
    "meta": {"by": "test"},
}
REAL = machsel.MachineSpec("real", "/dev/cu.usbmodem9", "D6B0C1")


def isolate(tmp_path, monkeypatch) -> None:
    """The calibration, state dir and relink timing of one test (call it from an autouse fixture)."""
    monkeypatch.setenv("SP2_STATE_DIR", str(tmp_path / "state"))
    monkeypatch.setenv("SP2_CALIBRATION", str(tmp_path / "cal.json"))
    seed_cal(calmodel.validate(GOOD), tmp_path / "cal.json")  # rev 1: the file the claim's marker sits beside
    monkeypatch.setattr(relink_mod, "LOOK", 0.01)
    monkeypatch.setattr(relink_mod.machsel, "resolve", lambda spec, ports=None: REAL)
    monkeypatch.setattr(RealLive, "hold", lambda self, why=None, label="idle": None)  # (the fake session has no runner)


class Fake:
    """A session stand-in with the real session's teardown surface (tests/livestub.py session_stub): its close appends to `trace`, and raises when asked."""

    def __init__(self, trace: list, close_raises: bool = False):
        self.__dict__.update(vars(session_stub()))
        self.trace, self.close_raises, self.closed = trace, close_raises, False

    def close(self, stop: bool = True) -> None:
        self.closed = True
        self.trace.append("closed")
        if self.close_raises:
            raise RuntimeError("close failed")


def make_live() -> RealLive:
    absent = Session.absent("no USB device with serial 'D6B0C1' is plugged in")
    return RealLive(cast(Any, absent), machsel.parse("real:sn:D6B0C1"), {}, lambda m: None, LeaseStub(), 1.0)


def port_is_unmarked() -> bool:
    return not CalStore().port.held_path().exists() and owner.read() is None
