"""The emulator's reply path against what the board knows (hwc/motor/emu/world.py _reply, firmware/g474/src/hal_core.c frame_end): a drive's
reply marks its bus busy to the core only at its last bit (fw_can_rx), and the receive interrupt may run up to one intermission before a
frame's end. The sim never delivered early, so only the C unit test (ut_bus.c) covered that path; here the same reply, delivered early,
must leave the core's tick where an on-time delivery does."""

from collections.abc import Callable

import numpy as np

from hwc.motor.emu import can
from host.emu.corebuild import BUILD
from hwc.motor.emu.lib import FwC
from hwc.motor.emu.world import FACTORY, World
from tests.conftest import cold_clocks
from tests.g474c.world import cal_and_start

BUS_FREE = 109  # sl_core_get's `f->bus[i].free`
INTERMISSION = 3 / can.CAN_BIT_RATE  # s: three bit times, the least the wire keeps between frames


def _world(seed: int = 3, cls=World) -> World:
    rng = np.random.default_rng(seed)
    clocks = cold_clocks(seed)
    abs0, cal, theta0 = cal_and_start(clocks, rng)
    return cls(abs0, cal, theta0, clocks, fw=FwC(BUILD, 0.0))


def reply(w: World) -> float:
    """Drive 0 answers a 0x31 read: the reply is queued on its bus. -> its last bit's time."""
    served = w.reply(0, bytes([0x31]) + (0x123456).to_bytes(6, "big"))
    w.now = 0.0
    served(0.0)
    return w.buses[0].flight[0][0]


class _Capturing(World):
    """A World that records each reply's body and the time it is served at."""

    def __init__(self, *a, **k):
        super().__init__(*a, **k)
        self.got: list[bytes] = []
        self.served: list[tuple[bytes, float]] = []

    def reply(self, leg: int, payload: bytes | Callable[[], bytes]) -> Callable[[float], None]:
        body = payload() if callable(payload) else payload
        self.got.append(body)
        served = super().reply(leg, payload)

        def timed(ts: float) -> None:
            self.served.append((body, ts))
            served(ts)

        return timed


def test_the_crude_world_answers_a_follow_faults_diagnosis_reads():
    """#1691: fw_follow_diag.c's diagnosis reads 0x34 (the IO byte: no input wired in the sim, 0) and 0x00 0x90 (the end-limit
    config: an unsupported read answers FF FF); the plain World must model both."""
    rng = np.random.default_rng(3)
    clocks = cold_clocks(3)
    abs0, cal, theta0 = cal_and_start(clocks, rng)
    w = _Capturing(abs0, cal, theta0, clocks, fw=FwC(BUILD, 0.0))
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


def test_a_fresh_drives_settings_page_is_the_manuals_defaults():
    """#1760: FACTORY is the SERVO42D manual's defaults, cited at the dict (hwc/motor/emu/world.py): 0x8C 01 01
    (04-config-commands.md:103), 0x82 02 CR_vFOC (04:19), 0x96 Kp220/Ki100 (07-pid-tuning.md:19-20) and
    Kd270/Kv320 (07:26-27), 0x9B 04 = 50 % holding (04 "Set Holding Current %"), 0x84 16 subdivisions (the
    vendored manual states no default; 05-motion-commands.md:10 takes the speed word as rpm at 16/32/64), 0x95 enable 1/threshold 200 (04:121-122), 0x4A off (11-multi-motor-sync.md:38);
    0x83 3000 mA (no manual default, 04:26-27; the flash value machine.h FW_CURRENT_MA_DEFAULT states).
    The boot overwrites these (tests/test_g474c_provision.py pins the provisioned values)."""
    assert FACTORY == {
        (0x8C, None): b"\x01\x01",
        (0x82, None): b"\x02",
        (0x83, None): b"\x0b\xb8",
        (0x84, None): b"\x10",
        (0x9B, None): b"\x04",
        (0x96, 0): b"\x00\xdc\x00\x64",
        (0x96, 1): b"\x01\x0e\x01\x40",
        (0x95, None): b"\x01\x00\xc8",
        (0x4A, None): b"\x00",
    }


def test_an_ack_mode_drive_answers_an_f5_with_unasked_start_and_completion_frames():
    """#1761: no boot path reaches this (fw_boot.c FULL writes 0x8C 00 00 third, before B_ORIGIN and any F5;
    the ADOPT path sends F7, never F5), so inject the F5 at the drive directly and pin both frames and the
    model's fixed offsets (+0.2 ms start, +5 ms completion; on a real drive the completion waits for the
    trajectory's end, bench/results/2026-10-17-servo42d-bus). XX gates the start frame, YY the completion,
    XX=0 answers nothing (04-config-commands.md:99-109); a drive that does not take F5 (no supply) answers
    nothing either."""
    f5 = b"\xf5\x0b\xb8\x00" + (100).to_bytes(3, "big", signed=True)
    ta = 1.0
    cases = [
        (b"\x01\x01", [(b"\xf5\x01", ta + 2e-4), (b"\xf5\x02", ta + 5e-3)]),
        (b"\x01\x00", [(b"\xf5\x01", ta + 2e-4)]),
        (b"\x00\x00", []),
        (b"\x00\x01", []),
    ]
    for ack, want in cases:
        w = _world(cls=_Capturing)
        assert isinstance(w, _Capturing)
        w.regs[0][(0x8C, None)] = ack
        w.at_drive(0, f5)(ta)
        assert w.served == want, (ack, w.served)
        assert w.unsolicited[0] == len(want)
    w = _world(cls=_Capturing)
    assert isinstance(w, _Capturing)
    w.p.drives[0].cut()
    w.at_drive(0, f5)(ta)
    assert w.served == [] and w.unsolicited[0] == 0
