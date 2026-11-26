"""The silent F5 hang (bench 2026-11-25, docs/hardware/controller-g474.md §6) injected into the emulated machine: a drive that
takes F5, answers reads with a frozen position and flags nothing. The firmware's own follow check (core/fw_reads.c follow_check)
must fault it, and hold -> release -> Enable must work after it (the hang_hunt/recover flow). Link seconds; see test_real_emu."""
import os

import numpy as np

from host import machsel
from host.host import Follow, Hold
from host.realsession import Session
from ident import servo

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))
LEG = 4


def _enable(s, timeout=30.0):
    end = s.clock.now() + timeout
    while True:
        try:
            return s.power("enable")
        except ValueError as e:
            if "moving" not in str(e) or s.clock.now() > end:
                raise
            s.clock.sleep(0.2)


def test_a_frozen_drive_is_faulted_by_the_firmware_and_the_flow_recovers():
    s = Session.open(machsel.parse("emu"), scale=SCALE, emu={"booted": True, "seed": 5}, link_timeout=0.4)
    emu = s.emulator
    assert emu is not None
    try:
        assert s.wait("stopped", 60), s.status()  # (found on at connect, stopped by the host)
        _enable(s)
        assert s.wait("on", 10), s.status()
        with s.runner.lock:
            q0 = s.host.q.copy()
            s.host.mode = Follow(lambda tau: servo.excite(tau % 2.5, 0.6), 30.0)  # (bench.hang_hunt's stream)
        s.clock.sleep(1.0)
        assert s.status().state == "on", s.status()  # a streaming machine is healthy until the fault
        t_inject = s.clock.now()
        emu.command(f"fault {LEG} frozen_f5")
        while s.status().state == "on" and s.clock.now() - t_inject < 5.0:
            s.clock.sleep(0.02)
        st = s.status()
        latency = s.clock.now() - t_inject
        assert st.state == "fault" and st.fault and f"leg {LEG}" in st.fault and "does not follow F5" in st.fault, st
        assert 0.3 < latency < 1.5, latency  # the real hang: read still 668 ms when the firmware faulted it
        print(f"emu frozen leg {LEG}: fault after {latency:.3f} s: {st.fault}")
        with s.runner.lock:
            s.host.mode = Hold(s.host.setpoint)
        emu.command(f"fault {LEG} frozen_f5 off")
        for _ in range(10):
            try:
                s.power("release", force=True)
                break
            except ValueError:
                s.clock.sleep(0.2)
        assert s.wait("off", 10), s.status()  # (release out of the fault, as bench/recover.py)
        s.clock.sleep(0.5)
        _enable(s)
        assert s.wait("on", 10), s.status()
        assert np.isfinite(q0).all()
    finally:
        s.close()
