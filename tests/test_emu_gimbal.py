"""The emulator as the pan-tilt gimbal (`--machine gimbal`): its own firmware build, two drive models on one bus, and the plant of an MJCF the
caller names. The model here is a made-up two-hinge one (the gimbal's own lives in its repo), without friction and with
ranges the moves pass: the emulator's joint settings (host/emu/gimbal.toml) and its endless axes are what let it enable and get there. The frames are packed here because host/link/wire.py
is the six-leg Stewart's: the layouts are its, with two entries."""

import math
import os
import select
import struct
import time
import tty

import numpy as np
import pytest

from host.base.linkvocab import ACTIONS, STATES
from host.emu import board as B
from host.emu.process import launch
from host.link import wire
from host.link.wireframe import cobs_decode, frame

RATE = 800.0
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


def config(c) -> bytes:
    return frame(wire.T_CONFIG, struct.pack("<H2B2b2h2H", 1, *c.legmap, *c.sign, *c.turns, *c.current_ma))


class Rig:
    """The board, and a host that sends it frames at link time."""

    def __init__(self, mjcf):
        self.b = B.build(3, machine="gimbal", mjcf=mjcf)
        self.w, self.app = self.b.world, self.b.app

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
            self.send(frame(wire.T_TARGET, struct.pack("<q2f", round(self.w.p.t * 1e6), *q)))
            self.run(1 / RATE)

    def state(self) -> tuple[str, str]:
        st = self.app.status(self.w.p.t)
        return STATES[st["state"]], st["fault"] if st["has_fault"] else ""

    def enable(self) -> np.ndarray:
        """Configured and on, holding where it stands; that angle, in the firmware's frame: the one it reports once on, which the first
        TARGET's acceleration is judged from (0.009 deg off it at 800 Hz is over the pan's limit)."""
        self.send(config(self.b.calib))
        self.run(6.0)
        assert self.state() == ("off", "")
        q = self.app.status(self.w.p.t)["q"]
        self.send(frame(wire.T_POWER, struct.pack("<HB", 2, ACTIONS.index("enable") + 1)))
        for _ in range(1000):
            self.run(0.01)
            if self.state()[0] == "on":
                q = self.app.status(self.w.p.t)["q"]
                self.stream(0.1, q)
                return q
        raise AssertionError(self.state())

    def at(self, q) -> np.ndarray:
        """How far each output stands from where the firmware's angle `q` is, deg."""
        return np.degrees(self.w.p.cranks() - (np.asarray(q) - self.b.err))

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
    stood = rig.w.p.cranks()
    assert rig.state() == ("on", "") and np.abs(rig.speed()).max() < 1.0, (rig.state(), rig.speed())
    assert np.abs(rig.at(mid)).max() < 1.0, rig.at(mid)
    rig.stream(1.0, mid, goal)  # no MOTION was asked for: the hold stands
    assert np.degrees(np.abs(rig.w.p.cranks() - stood)).max() < 0.2


@pytest.mark.parametrize("leg", [0, 1])
def test_a_drive_that_goes_silent_faults_its_own_axis(mjcf, leg):
    rig = Rig(mjcf)
    q0 = rig.enable()
    rig.w.fault(leg, "mute")
    rig.stream(0.5, q0)
    state, fault = rig.state()
    assert state == "fault" and fault.startswith(f"legs [{leg}]: no reply"), (state, fault)


def test_a_supply_that_comes_up_late_is_waited_out_and_the_drives_keep_their_settings(mjcf):
    rig = Rig(mjcf)
    rig.w.motor(False)
    rig.send(config(rig.b.calib))
    rig.run(2.0)
    assert rig.state() == ("booting", "") and rig.w.writes == [0, 0]
    rig.w.motor(True)
    rig.run(6.0)
    assert rig.state() == ("off", "")
    assert [r[(0x82, None)] for r in rig.w.regs] == [b"\x04", b"\x04"]  # SR_CLOSE, over the factory's b"\x02"


def status_state(body: bytes) -> str | None:
    """The state a two-drive STATUS frame says (None: another frame)."""
    if body[0] != wire.T_STATUS:
        return None
    head, legs = struct.calcsize("<HBBIIqq"), struct.calcsize("<2q2f2BHHB")
    assert len(body) == 1 + head + legs + 1 + body[1 + head + legs] + 2, len(body)  # (the text's length, then the crc)
    return STATES[body[3]]


def test_the_process_speaks_the_gimbals_wire_on_a_pty(mjcf):
    emu = launch(machine="gimbal", mjcf=mjcf, seed=3)
    try:
        fd = os.open(emu.device, os.O_RDWR | os.O_NOCTTY)
        tty.setraw(fd)
        os.write(fd, config(emu.calib))
        buf, states, end = b"", [], time.monotonic() + 60.0
        while states[-1:] != ["off"]:
            assert time.monotonic() < end, states[-3:]
            if select.select([fd], [], [], 0.1)[0]:
                *frames, buf = (buf + os.read(fd, 4096)).split(b"\0")
                states += [s for f in frames[1:] if f and (s := status_state(cobs_decode(f)))]
        os.close(fd)
    finally:
        emu.close()
