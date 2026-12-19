"""Every CONFIG carries a reference, wire rev 2's q_ref tail (#517): the keeper's last pose while its file holds this calibration's frame, else
home (the frame at home is -zero). The window the turns name decides a cold boot only when a CONFIG has no reference at all, and the host
never sends one, so a calibration written off home (a re-zero) boots right at home. A scripted G474 on a pty (tests/fake_g474.py) records the
CONFIG it was sent."""

import time
from typing import cast

import pytest

from host.link.calmodel import Calib
from host.base.clock import Clock
from host.base.eventlog import EventLog
from host.rtclient.machine import RtMachine
from host.safety import continuity as c
from host.safety.lastpose import GateMachine, Keeper
from tests.fake_g474 import FakeG474
from tests.rtstub import daemon_binary

BASE = Calib((1, 2, 3, 4, 5, 6), (1, -1, 1, -1, 1, -1), (0, 1, -2, 3, 0, 5), (0.0,) * 6)
ZERO = (0.01, -0.02, 0.03, 0.0, -0.05, 0.1)  # rad: the encoders' zero errors (home is -zero, not 0)
NEW = Calib(
    BASE.legmap, BASE.sign, (0, 1, -2, 3, 0, 6), ZERO
)  # the turns differ from the G474's: a CONFIG goes out at the handshake
WAIT_S = 3.0


@pytest.fixture
def g474():
    g = FakeG474(state="off", cfg=BASE.config().crc)
    yield g
    g.close()


def _machine(g: FakeG474) -> RtMachine:
    clock = Clock()
    return RtMachine(g.device, NEW, daemon_binary(), clock, EventLog(clock=clock), link_timeout=0.5)


def _as_gate(m: RtMachine) -> GateMachine:
    # RtMachine.boot_ref may name a None leg (tuple[float | None, ...]); GateMachine.boot_ref is typed tuple[float, ...] (host/safety/lastpose.py). Issue #1563.
    # The product keeper takes the real RtMachine as is, so the test passes it through the protocol, not a double.
    return cast(GateMachine, m)


def _until(pred, what):
    end = time.monotonic() + WAIT_S
    while time.monotonic() < end:
        if pred():
            return
        time.sleep(0.01)
    raise AssertionError(what)


def _frame(calib: Calib) -> c.Frame:
    return c.Frame(sign=list(calib.sign), turns=list(calib.turns), cal_rev=None)


def test_a_config_without_a_keeper_names_home_as_its_reference(g474):
    m = _machine(g474)
    m.open()
    try:
        _until(lambda: g474.configs, "the G474 was sent no CONFIG")
        assert g474.configs[0].q_ref is not None
        assert g474.configs[0].q_ref == pytest.approx(NEW.home_crank(), abs=1e-6)  # float32 on the wire
    finally:
        m.close()


def test_a_config_names_the_keepers_last_pose_while_its_file_holds_the_frame(g474, tmp_path):
    path = str(tmp_path / "last_pose.json")
    last = (0.3, -0.2, 0.1, 0.4, -0.5, 0.25)  # the G474's angles at the last rest, whole turns included
    c.write_last_pose(path, last, _frame(NEW), 1, time.time())
    m = _machine(g474)
    Keeper(_as_gate(m), path)  # (sets the machine's boot_ref, as the real session does)
    m.open()
    try:
        _until(lambda: g474.configs, "the G474 was sent no CONFIG")
        assert g474.configs[0].q_ref == pytest.approx(last, abs=1e-6)
    finally:
        m.close()


def test_a_last_pose_of_another_frame_is_not_a_reference(g474, tmp_path):
    path = str(tmp_path / "last_pose.json")
    c.write_last_pose(path, (0.3,) * 6, _frame(BASE), 1, time.time())  # the file was written under BASE's turns
    m = _machine(g474)
    Keeper(_as_gate(m), path)
    m.open()
    try:
        _until(lambda: g474.configs, "the G474 was sent no CONFIG")
        assert g474.configs[0].q_ref == pytest.approx(NEW.home_crank(), abs=1e-6)  # home, not the other frame's pose
    finally:
        m.close()
