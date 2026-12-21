"""The emulator's reply path against what the board knows (host/emu/world.py _reply, firmware/g474/src/hal_core.c frame_end): a drive's
reply marks its bus busy to the core only at its last bit (fw_can_rx), and the receive interrupt may run up to one intermission before a
frame's end. The sim never delivered early, so only the C unit test (ut_bus.c) covered that path; here the same reply, delivered early,
must leave the core's tick where an on-time delivery does."""

from collections.abc import Callable

import numpy as np

from hw import can
from host.emu.lib import FwC
from host.emu.world import World
from tests.conftest import cold_clocks
from tests.g474c.world import cal_and_start

BUS_FREE = 109  # sl_core_get's `f->bus[i].free`
INTERMISSION = 3 / can.CAN_BIT_RATE  # s: three bit times, the least the wire keeps between frames


def _world(seed: int = 3) -> World:
    rng = np.random.default_rng(seed)
    clocks = cold_clocks(seed)
    abs0, cal, theta0 = cal_and_start(clocks, rng)
    return World(abs0, cal, theta0, clocks, fw=FwC(0.0))


def reply(w: World) -> float:
    """Drive 0 answers a 0x31 read: the reply is queued on its bus. -> its last bit's time."""
    served = w.reply(0, bytes([0x31]) + (0x123456).to_bytes(6, "big"))
    w.now = 0.0
    served(0.0)
    return w.buses[0].flight[0][0]


class _Capturing(World):
    """A World that records the reply body each served frame carries (evaluated as the drive serves it)."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.got: list[bytes] = []

    def reply(self, leg: int, payload: bytes | Callable[[], bytes]) -> Callable[[float], None]:
        self.got.append(payload() if callable(payload) else payload)
        return super().reply(leg, payload)


def test_the_crude_world_answers_a_follow_faults_diagnosis_reads():
    """#1691: fw_boot.c's diagnosis reads 0x34 (the IO byte: no input wired in the sim, 0) and 0x00 0x90 (the end-limit
    config: an unsupported read answers FF FF); the plain World must model both."""
    rng = np.random.default_rng(3)
    clocks = cold_clocks(3)
    abs0, cal, theta0 = cal_and_start(clocks, rng)
    w = _Capturing(abs0, cal, theta0, clocks, fw=FwC(0.0))
    w.at_drive(0, b"\x34")(0.0)
    assert w.got == [b"\x34\x00"]
    w.at_drive(0, b"\x00\x90")(0.0)
    assert w.got == [b"\x34\x00", b"\x90\xff\xff"]


def test_a_reply_marks_its_bus_busy_to_the_core_only_at_its_last_bit():
    w = _world()
    end = reply(w)
    assert w.fw.get(BUS_FREE, 0) < end  # the board has not seen the reply yet: nothing on the wire for it
    w.now = end
    w.buses[0].step(end)
    assert w.fw.get(BUS_FREE, 0) == end


def test_plain_world_steps_the_hardened_boot_past_the_version_read():
    """#1695: the core is always the hardened one now, so its boot's first provisioning frame is the 0x40 version read
    (B_VER, fw_boot.c), then the config reads and writes; the plain World must answer every one it sends (it raised
    AssertionError at B_VER instead, the answers living only in the settings layer)."""
    w = _world()
    while w.p.t < 2.0 and w.snap()["state"] != "off":
        w.step()
    assert w.snap()["state"] == "off", w.snap()["fault"]
    sent = [code for _, _, code in w.sent]
    assert 0x40 in sent and 0x8C in sent  # (the version read, then ack mode off: provisioning ran)


def test_a_reply_delivered_up_to_an_intermission_early_is_timed_as_on_time():
    def tick(early: bool):
        w = _world()
        end = reply(w)
        w.now = end - INTERMISSION if early else end  # the receive interrupt runs before the frame's end
        w.buses[0].step(end)
        s = w.snap()
        return s["phase"][0], s["period"][0]

    on_time, early = tick(False), tick(True)
    assert not np.isnan(on_time[0])  # a sample was taken
    assert early == on_time
