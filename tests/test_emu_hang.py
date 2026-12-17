"""The silent F5 hang (bench 2026-11-25, docs/hardware/controller-g474.md §6) injected into the emulated machine: a drive that
takes F5, answers reads with a frozen position and flags nothing. The firmware's own follow check (firmware/g474/core/fw_reads.c follow_check)
must fault it, and hold -> release -> Enable must work after it (the hang_hunt/recover flow). Link seconds; see test_real_emu."""

import os

import numpy as np
import pytest

from host.session import machsel
from host.session.host import Follow, Hold
from host.served.realsession import Session
from host.rules.excite import FULL, excite
from host.cal.calibrate import HOME
from tests.realws import enable_at_rest
from tests.emufix import powered

AMP = 0.25 / FULL  # the excitation this test has always run: 0.25 of the pre-#1293 stream (scale is a fraction of FULL)

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))
LEG = 4


@pytest.mark.parametrize("seed", [5, 7])
def test_a_frozen_drive_is_faulted_by_the_firmware_and_the_flow_recovers(seed):
    s = Session.open(machsel.parse("emu"), scale=SCALE, emu=powered({"booted": True, "seed": seed}))
    emu = s.emulator
    assert emu is not None
    try:
        assert s.wait("stopped", 60), s.status()  # (found on at connect, stopped by the host)
        enable_at_rest(s)
        assert s.wait("on", 10), s.status()
        while (
            s.host.power != "on"
        ):  # (the host's tick turns the mode into Hold(measured) on its transition into on: a Follow set before it is overwritten)
            s.clock.sleep(0.01)
        s.clock.sleep(0.1)
        with s.runner.lock:
            h = s.host
            q0 = h.q.copy()
            qh, _ = h.ik.reach(HOME, h.q)
            last = [HOME.copy()]

            def stream(
                tau,
            ):  # the excitation about where the platform stands (no step at its start), at the real machine's default
                q, _ = h.ik.reach(
                    excite(tau % 2.5, AMP), qh
                )  # scale: inside the crank-acceleration cap (×0.6 peaks 10,134 deg/s²: the acceleration guard stopped it)
                last[0] = h.ik.forward(q0 + (q - qh), last[0])
                return last[0]

            h.mode = Follow(stream, 30.0)
        s.clock.sleep(1.0)
        assert s.status().state == "on", s.status()  # a streaming machine is healthy until the fault
        t_inject = s.clock.now()
        emu.command(f"fault {LEG} frozen_f5")
        trace = []
        while s.status().state == "on" and s.clock.now() - t_inject < 5.0:
            s.clock.sleep(0.02)
            trace.append((round(s.clock.now() - t_inject, 2), np.degrees(s.status().q).round(1).tolist()))
        st = s.status()
        latency = s.clock.now() - t_inject
        assert st.state == "fault" and st.fault and f"leg {LEG}" in st.fault and "does not follow F5" in st.fault, (
            st.state,
            st.fault,
            trace[::10],
            s.runner.failed,
            dict(s.machine.stats),
            type(s.host.mode).__name__,
            np.degrees(s.host.q).round(1).tolist(),
            np.round(s.host.setpoint, 2).tolist(),
            [(e["kind"], e.get("why") or e.get("action")) for e in s.log.events()[-8:]],
        )
        assert latency < 1.5, (
            latency
        )  # (FW_FOLLOW_WIN 0.3 s of a still read, the stream's travel in it; the real hang: 668 ms)
        print(f"emu frozen leg {LEG}: fault after {latency:.3f} s: {st.fault}")
        with s.runner.lock:
            s.host.mode = Hold(s.host.setpoint)
        emu.command(f"fault {LEG} frozen_f5 off")
        for _ in range(
            10
        ):  # a drive refuses F3 0 while its shaft still runs (the firmware says "release: legs [...] refused" and faults): asked again once it has slowed
            try:
                s.drive_power("release")
            except ValueError:
                pass
            s.clock.sleep(0.5)
            if s.status().state == "off" and set(s.status().drives) == {"off"}:
                break
        assert s.status().state == "off" and set(s.status().drives) == {"off"}, s.status()
        s.clock.sleep(0.5)
        enable_at_rest(s)
        assert s.wait("on", 10), s.status()
        assert np.isfinite(q0).all()
    finally:
        s.close()
