"""controller-g474 §6 step 2 on the C core, against drives at the manual's factory defaults (hwc/motor/emu/world.py
FACTORY; #1760): ack mode on (0x8C 01 01, an ack-mode drive says "run done" after each F5 with a frame nobody
asked for, which collides with the polling), mode and PID not ours (0x82 02, 0x96 manual), the rest already the
provisioned values (0x95, 0x4A, and 0x83 at the default current). The boot provisions every drive before
anything that moves it, checks each write's answer, and a drive that refuses one stops the boot in fault."""

from __future__ import annotations

import numpy as np

from tests.conftest import cold_clocks
from host.emu.corebuild import BUILD
from hwc.motor.emu import lib as c
from hwc.motor.emu.world import FACTORY, World
from tests.g474c.world import cal_and_start

LATE = {0xF3, 0xF5, 0x92, 0x3D, 0xF7}  # what moves a drive, or is the first thing that does


def build(seed: int = 3, **k) -> World:
    rng = np.random.default_rng(seed)
    clocks = cold_clocks(seed)
    abs0, cal, theta0 = cal_and_start(clocks, rng)
    return World(abs0, cal, theta0, clocks, fw=c.FwC(BUILD, 0.0), **k)


def run(w: World, until: float, enable_at: float | None = None, stream_from: float | None = None) -> None:
    q, k = None, 0
    while w.p.t < until:
        t = w.p.t
        if enable_at is not None and t >= enable_at:
            w.power("enable")
            enable_at = None
        if stream_from is not None and t >= stream_from:
            q = w.snap()["q"] if q is None else q
            while k * 1.25e-3 + 0.5e-3 <= t - stream_from:
                w.usb(q, stream_from + k * 1.25e-3)
                k += 1
        w.step()


def test_the_hardened_boot_provisions_before_anything_moves_a_drive_and_no_frame_is_unasked_after():
    w = build()
    run(w, 0.6, enable_at=0.3, stream_from=0.45)
    assert w.snap()["state"] in ("on", "enabling")
    assert sum(w.unsolicited) == 0
    for leg in range(6):
        r = w.regs[leg]
        assert r[(0x8C, None)] == b"\x00\x00" and r[(0x82, None)] == b"\x05" and r[(0x83, None)] == bytes([0x0B, 0xB8])
        assert r[(0x95, None)] == b"\x01\x00\xc8" and r[(0x4A, None)] == b"\x00" and r[(0x96, 1)] == b"\x00\x00\x00\x00"
        assert r[(0x96, 0)] == b"\x04\x00\x00\x00"  # (FW_KP 1024, Ki 0: fw_cfg.h, fw_boot.c B_PID0)
        mine = [code for _, ident, code in w.sent if ident == w.addr[leg]]
        assert mine.index(0x8C) < min(
            mine.index(x) for x in LATE if x in mine
        )  # ack mode off before the first command that moves it
        assert 0x98 in mine and 0x9D in mine and 0x01 in mine and mine.count(0x8C) == 1


def test_a_drive_that_keeps_its_settings_is_not_written_again():
    w = build()
    run(w, 0.4)
    w2 = build(regs=w.regs)
    run(w2, 0.4)
    assert (
        w2.snap()["state"] == "off" and w2.writes == [0] * 6
    )  # (C4: a flash write for nothing leaves the drive deaf for 5 ms)


def test_a_drive_that_refuses_a_setting_is_a_fault_naming_it_not_an_off_machine():
    # a setting a drive already holds is never written (C4), and three manual defaults already are the
    # provisioned values (0x83 at the default current, 0x95, 0x4A; #1760): start leg 2 from a stale value
    # for the code under test so the boot reaches its write (0x01 is written blind, no regs entry).
    stale = {
        (0x8C, None): b"\x01\x01",
        (0x82, None): b"\x02",
        (0x83, None): b"\x03\x20",
        (0x96, 0): b"\x00\xdc\x00\x64",
        (0x96, 1): b"\x01\x0e\x01\x40",
        (0x95, None): b"\x00\x00\x40",
        (0x4A, None): b"\x01",
    }
    for code in (0x8C, 0x82, 0x83, 0x96, 0x95, 0x4A, 0x01):
        regs = [dict(FACTORY) for _ in range(6)]
        for key, val in stale.items():
            if key[0] == code:
                regs[2][key] = val
        w = build(refuse={(2, code)}, regs=regs)
        run(w, 0.5)
        st = w.snap()
        assert st["state"] == "fault" and f"leg 2: setting 0x{code:02X} refused" in st["fault"], (code, st["fault"])
        assert w.power("enable") != ""  # and it does not enable
