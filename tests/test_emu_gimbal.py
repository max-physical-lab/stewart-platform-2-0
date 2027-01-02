"""The emulator as the pan-tilt gimbal (`--machine gimbal`): its own firmware build, two drive models on one bus, and the plant of an MJCF the
caller names. The model here is a made-up two-hinge one (the gimbal's own lives in its repo), without friction and with
ranges the moves pass: the emulator's joint settings (firmware/g474/machines/gimbal/sim.toml) and its endless axes are what let it enable and get there.
"""

import math
import os
import select
import time
import tty

import numpy as np
import pytest

from hwc.motor import fwcfg
from host.base import machines
from hwc.motor.emu import board as B
from hwc.motor.emu.emulator import build_board, machine_build
from core import paths
from host.emu.process import launch
from hwc.motor import wire

RATE = 800.0
GIMBAL = fwcfg.machine(machines.header("gimbal"))
MJCF = """<mujoco><compiler angle="radian"/><option integrator="implicitfast"/>
<worldbody><body name="pan"><joint name="pan" type="hinge" axis="0 0 1" range="-0.3 0.3" armature="4.608e-4"/>
<inertial pos="0 0 0.05" mass="1.5" diaginertia="0.015 0.015 0.012"/>
<body name="tilt" pos="0 0 0.14"><joint name="tilt" type="hinge" axis="1 0 0" range="-0.2 0.2" armature="2.048e-4"/>
<inertial pos="0 0.004 -0.04" mass="0.3" diaginertia="1e-3 1e-3 1e-3"/></body></body></worldbody>
<actuator><position name="pan" joint="pan"/><position name="tilt" joint="tilt"/></actuator></mujoco>"""


@pytest.fixture(scope="module")
def mjcf(tmp_path_factory):
    path = tmp_path_factory.mktemp("gimbal") / "two_hinges.xml"
    path.write_text(MJCF)
    return str(path)


def encode(msg) -> bytes:
    return wire.encode(msg, GIMBAL)


class Rig:
    """The board, and a host that sends it frames at link time."""

    def __init__(self, mjcf, supply=True):
        self.b = build_board(
            *machine_build(machines.header("gimbal").parent, (paths.FW_G474.parent / "common",)), mjcf, 3
        )
        self.w, self.app = self.b.world, self.b.app
        if supply:
            B.switch_on(self.b)

    def send(self, data: bytes) -> None:
        self.app.rx(self.w.p.t, data)
        self.w.emit()

    def run(self, seconds: float) -> None:
        self.w.advance(self.w.p.t + seconds)
        self.w.emit()

    def stream(self, seconds: float, q0, q1=None) -> None:
        """TARGETs at 800 Hz from `q0` to `q1` (rest to rest, a cosine), or standing at `q0`."""
        n = round(seconds * RATE)
        for k in range(1, n + 1):
            s = (1 - math.cos(math.pi * k / n)) / 2
            q = np.asarray(q0) + (0 if q1 is None else s * (np.asarray(q1) - q0))
            self.send(encode(wire.Target(self.w.p.t, q)))
            self.run(1 / RATE)

    def state(self) -> tuple[str, str]:
        st = self.app.status(self.w.p.t)
        return wire.STATES[st["state"]], st["fault"] if st["has_fault"] else ""

    def enable(self) -> np.ndarray:
        """Configured and on, holding where it stands; that angle, in the firmware's frame: the one it reports once on, which the first
        TARGET's acceleration is judged from (0.009 deg off it at 800 Hz is over the pan's limit)."""
        self.send(encode(self.b.calib.config(1)))
        self.run(6.0)
        assert self.state() == ("off", "")
        q = self.app.status(self.w.p.t)["q"]
        self.send(encode(wire.PowerCmd(2, "enable", None)))
        for _ in range(1000):
            self.run(0.01)
            if self.state()[0] == "on":
                q = self.app.status(self.w.p.t)["q"]
                self.stream(0.1, q)
                return q
        raise AssertionError(self.state())

    def at(self, q) -> np.ndarray:
        """How far each output stands from where the firmware's angle `q` is, deg."""
        return np.degrees(self.w.p.outputs() - (np.asarray(q) - self.b.err))

    def speed(self) -> np.ndarray:
        """Output deg/s."""
        return np.degrees([dv.omega for dv in self.w.p.drives]) / self.w.m.ratio


def test_both_axes_reach_a_commanded_angle_and_hold(mjcf):
    rig = Rig(mjcf)
    q0 = rig.enable()
    goal = q0 + [0.6, -0.4]
    rig.stream(1.5, q0, goal)
    rig.stream(1.5, goal)
    assert rig.state() == ("on", "")
    assert np.abs(rig.at(goal)).max() < 0.2 and np.abs(rig.speed()).max() < 1.0, (rig.at(goal), rig.speed())


def test_a_silent_host_leaves_both_axes_standing_and_a_stream_that_comes_back_moves_nothing(mjcf):
    rig = Rig(mjcf)
    q0 = rig.enable()
    mid, goal = q0 + [0.3, -0.2], q0 + [0.6, -0.4]
    rig.stream(1.0, q0, mid)
    rig.run(1.0)  # silence
    stood = rig.w.p.outputs()
    assert rig.state() == ("on", "") and np.abs(rig.speed()).max() < 1.0, (rig.state(), rig.speed())
    assert np.abs(rig.at(mid)).max() < 1.0, rig.at(mid)
    rig.stream(1.0, mid, goal)  # no MOTION was asked for: the hold stands
    assert np.degrees(np.abs(rig.w.p.outputs() - stood)).max() < 0.2


@pytest.mark.parametrize("leg", [0, 1])
def test_a_drive_that_goes_silent_faults_its_own_axis(mjcf, leg):
    rig = Rig(mjcf)
    q0 = rig.enable()
    rig.w.fault(leg, "mute")
    rig.stream(0.5, q0)
    state, fault = rig.state()
    assert state == "fault" and fault.startswith(f"legs [{leg}]: no reply"), (state, fault)


def test_the_drives_stay_dark_until_the_motor_supply_is_on_and_are_set_up_when_it_comes(mjcf):
    rig = Rig(mjcf, supply=False)
    rig.send(encode(rig.b.calib.config(1)))
    rig.run(2.0)
    state, fault = (
        rig.state()
    )  # (as the Stewart: a CONFIG with no supply is refused by a fault, and the host sends it again once it is on)
    assert state == "fault" and fault.startswith("motor power off") and rig.w.writes == [0, 0], (
        state,
        fault,
        rig.w.writes,
    )
    B.switch_on(rig.b)
    rig.send(encode(rig.b.calib.config(1)))
    rig.run(6.0)
    assert rig.state() == ("off", "")
    assert [r[(0x82, None)] for r in rig.w.regs] == [b"\x04", b"\x04"]  # SR_CLOSE, over the factory's b"\x02"


def test_a_powered_start_is_configured_and_the_process_speaks_the_gimbals_wire_on_a_pty(mjcf):
    emu = launch(machine="gimbal", mjcf=mjcf, seed=3, unpowered=False)
    try:
        fd = os.open(emu.device, os.O_RDWR | os.O_NOCTTY)
        tty.setraw(fd)
        os.write(fd, encode(emu.calib.config(1)))  # no MPWR: the switch was closed at the start
        link, state, end = wire.Decoder(GIMBAL), None, time.monotonic() + 60.0
        while state != "off":
            assert time.monotonic() < end, state
            if select.select([fd], [], [], 0.1)[0]:
                for msg in link.feed(os.read(fd, 4096)):
                    if isinstance(msg, wire.StatusMsg):
                        state = msg.status.state
        os.close(fd)
    finally:
        emu.close()
