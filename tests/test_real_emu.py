"""The real link end to end without hardware: the host's real-machine code (host/realmachine.py, host/realrun.py,
host/realsession.py) over a pty to the emulated G474 (host/emulator.py: the Python firmware over the MuJoCo plant, in its own
process). Link time runs at SCALE of wall time on both sides (host/linkio.py Clock), so a loaded computer keeps up; every
time below is link seconds. Loads the simulator twice (this process's twin for Balance, the emulator's plant): in the lane
with n = 2."""

import math
import os
import signal
import time

import numpy as np
import pytest

from host import machsel
from host.realsession import Session

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.25"))  # 1.0: the wall clock itself (a timing run; the emulator must keep up)


@pytest.fixture(scope="module")
def cold():
    s = Session.open(machsel.parse("emu"), scale=SCALE, prepare=False)
    yield s
    s.close()


@pytest.fixture(scope="module")
def booted():
    s = Session.open(machsel.parse("emu"), scale=SCALE, emu={"booted": True, "seed": 3}, link_timeout=0.4)
    yield s
    s.close()


def _pose(s):
    with s.runner.lock:
        return s.host.measured().copy()


def test_a_cold_machine_boots_enables_holds_where_it_lies_stops_and_resumes(cold):
    s = cold
    assert s.wait("off", 60), s.status()  # booting: the G474 finds its origins from its calibration, the drives read
    st = s.status()
    assert st.fault is None and np.isfinite(st.q).all() and set(st.drives) == {"off"}
    s.clock.sleep(0.5)
    assert s.host.lost is None and s.host.power == "off"
    with pytest.raises(ValueError, match="stop: not while off"):
        s.power("stop")  # the G474's refusal, over the wire, as the simulator raises it
    before = _pose(s)
    s.power("enable")
    assert s.wait("on", 30), s.status()
    s.clock.sleep(1.0)
    drift = np.abs(_pose(s) - before)
    assert drift[:3].max() < 1.0 and drift[3:].max() < 0.2, drift  # held where it lay: Hold(measured) (host/host.py)
    assert s.host.resynced >= 1
    s.power("stop")
    assert s.wait("stopped", 10)
    s.power("enable")  # resume from the brake
    assert s.wait("on", 10)
    assert s.machine.stats["bad"] == 0 and s.machine.stats["losses"] == 0
    assert math.isfinite(s.host.sync.theta) and s.host.sync.theta != 0.0  # the G474's clock mapped (host/clocksync.py)
    j = s.runner.jitter()
    assert j["n"] > 100 and j["overruns"] < j["n"] * 0.05, j  # (the lateness is this computer's: reported, not bounded)
    print("\nLINK-EVIDENCE tick", j, "link", s.machine.stats, "theta", s.host.sync.theta)  # pytest -s: numbers for the docs
    kinds = [e["kind"] for e in s.log.events()]
    assert kinds.count("state") >= 4 and "release" not in [e.get("action") for e in s.log.events("power")]


def test_balance_hold_then_a_lost_uplink_is_a_safe_stop_and_a_dead_g474_a_fault_not_a_crash(booted):
    s = booted
    assert s.wait("on", 30)
    s.set_mode("balance")  # a certified way home, then Balance (no ball: it levels the plate about home)
    with s.runner.lock:
        approach = s.host.mode.approach[0].T
    s.clock.sleep(approach + 1.5)
    with s.runner.lock:
        home = s._twin[0].home.copy()
    assert s.runner.failed is None, (s.runner.failed, s.log.events()[-8:])
    held = _pose(s)
    assert np.abs(held[:3] - home[:3]).max() < 1.0 and np.abs(held[3:5]).max() < 0.3, (held, home, s.report(), approach, s.log.events("lost"))  # at home, level
    assert s.runner.failed is None and s.status().state == "on"
    # the uplink goes silent (SIGUSR1: the emulated G474 keeps listening): the host sees a loss and stops the drives
    emu = s.emulator.proc
    trace = [("held", s.clock.now(), held.round(3).tolist())]
    for _ in range(5):  # (still: a second of Balance's own motion)
        s.clock.sleep(0.2)
        trace.append(("pre", s.clock.now(), _pose(s).round(3).tolist()))
    os.kill(emu.pid, signal.SIGUSR1)
    end = s.clock.now() + 10
    while s.machine.stats["losses"] == 0 and s.clock.now() < end:
        s.clock.sleep(0.01)
    assert s.machine.stats["losses"] == 1
    st = s.status()
    assert st.state == "fault" and st.fault and "link lost" in st.fault
    s.clock.sleep(0.05)
    assert s.host.power == "fault"  # the host follows the encoders, no longer driving
    assert [e["kind"] for e in s.log.events() if e["kind"] in ("lost", "stop")][:2] == ["lost", "stop"]
    trace.append(("lost", s.clock.now(), _pose(s).round(3).tolist()))
    os.kill(emu.pid, signal.SIGUSR1)  # it comes back
    assert s.wait("stopped", 30), s.status()
    trace.append(("stopped", s.clock.now(), _pose(s).round(3).tolist()))  # braked and holding: the stop reached it; never enabled again by the host
    assert s.status().fault is None and set(s.status().drives) == {"on"} and s.machine.stats["reconnects"] == 1
    assert "release" not in [e.get("action") for e in s.log.events("power")]
    s.clock.sleep(1.0)
    trace.append(("after", s.clock.now(), _pose(s).round(3).tolist()))
    print("\nTRACE", *trace, sep="\n  ")
    drift = np.abs(_pose(s) - held)
    assert drift[:3].max() < 1.0 and drift[3:].max() < 0.3, drift  # the platform stayed where it was
    # the G474 dies: faults, no exception in the tick loop, the reconnect keeps trying
    emu.kill()
    emu.wait()
    end = time.monotonic() + 30
    while s.status().state != "fault" and time.monotonic() < end:
        time.sleep(0.02)
    fault = s.status().fault
    assert s.status().state == "fault" and fault and "link lost" in fault
    ticks = s.runner.ticks
    s.clock.sleep(1.0)
    assert s.runner.ticks > ticks + 20 and s.runner.failed is None
    assert s.machine.log.events("reconnect_failed")
