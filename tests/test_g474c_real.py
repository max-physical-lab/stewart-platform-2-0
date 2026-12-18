"""The C firmware behind the host's real-link code (host/machine/realmachine.py), end to end over a pty: the host's bytes go through
host/link/wire.py's encoder into the firmware's own USB codec, which drives the SERVO42D models on the CAN buses (host/emu/emulator.py
`--plant crude`: a unit inertia on each shaft, so these link tests are cheap; tests/test_real_emu.py has the MuJoCo plant). What is checked is the link's contract (docs/hardware/controller-g474.md §5-6): CONFIG gates the boot, a
refusal is the simulator's ValueError, a stalled PC is a hold and a long silence a release (#945), a lost uplink is
the host's stop (never release), a reset firmware is sent its CONFIG again and comes up in fault. Link time runs at SCALE of
wall time on both sides (host/base/clock.py Clock)."""

from __future__ import annotations

import os
import signal
import threading
import time

import numpy as np
import pytest

from host.emu.process import launch
from host.link.linkio import SerialTransport
from host.base.eventlog import EventLog
from host.machine.realmachine import RealMachine
from tests.emufix import powered

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.1"))  # link seconds per wall second: the C world is Python-stepped
TIMEOUT = 0.5  # link s without a STATUS that is a loss


class Rig:
    def __init__(self):
        self.emu = launch(timescale=SCALE, **powered({"plant": "crude"}))
        assert self.emu.clock is not None  # launch() made it: the emulator's link time, the one its world follows
        self.clock = self.emu.clock
        self.m = RealMachine(
            lambda: SerialTransport(self.emu.device),
            self.emu.calib,
            self.clock,
            EventLog(clock=self.clock),
            link_timeout=TIMEOUT,
        ).open()
        self.stream, self.hold = threading.Event(), None
        self._stop = threading.Event()
        self.thread = threading.Thread(target=self._feed, daemon=True)
        self.thread.start()

    def _feed(self) -> None:
        while not self._stop.is_set():
            if self.stream.is_set() and self.hold is not None:
                self.m.send(self.hold, self.clock.now())
            self.clock.sleep(1 / 200)

    def until(self, pred, link_s: float = 5.0) -> bool:
        """`pred` within `link_s` of LINK time (a loaded Mac steps the emulator slower than SCALE: a wall budget gave 5.3 s of the 9 s a 5.8 s release needed, 12-14),
        with a wall guard against a clock that stopped."""
        end, guard = self.clock.now() + link_s, time.monotonic() + 10 * self.clock.wall(link_s) + 30
        while self.clock.now() < end and time.monotonic() < guard:
            if pred():
                return True
            time.sleep(0.005)
        return False

    def state(self, name: str, link_s: float = 5.0) -> bool:
        return self.until(lambda: self.m.status().state == name, link_s)

    def close(self) -> None:
        self._stop.set()
        self.thread.join(2)
        self.m.close()
        self.emu.close()


@pytest.fixture
def rig():
    r = Rig()
    yield r
    r.close()


def test_boot_enable_hold_stop_resume_and_a_refusal_over_the_real_link(rig):
    m = rig.m
    assert rig.state("off", 20), m.status()  # booted from CONFIG's wiring: the origins found, the drives disabled
    st = m.status()
    assert st.fault is None and np.isfinite(st.q).all() and set(st.drives) == {"off"} and m.link.fw == 0xC0DE
    with pytest.raises(ValueError, match="stop: not while off"):
        m.power("stop")  # the firmware's refusal, as the simulator raises it
    rig.hold = st.q.copy()
    rig.stream.set()
    m.power("enable")
    assert rig.state("on", 10), m.status()
    rig.clock.sleep(0.5)
    st = m.status()
    assert np.abs(st.q - rig.hold).max() < 0.05 and st.fault is None  # held where it lay
    m.power("stop")
    assert rig.state("stopped", 5)
    m.power("enable")
    assert rig.state("on", 5)
    assert m.stats["bad"] == 0 and m.stats["losses"] == 0
    assert "release" not in [e.get("action") for e in m.log.events("power")]


def test_a_silent_pc_is_a_hold_however_long_and_never_a_release(rig):
    """#945: a stall of the PC is not a fault: past 250 ms the G474 holds (host_quiet), the stream coming back carries on with nobody touching it;
    a silence that never ends stays a hold (#953: no timer lets the drives go), and the host sent no stop or release of its own."""
    m = rig.m
    assert rig.state("off", 20)
    rig.hold = m.status().q.copy()
    rig.stream.set()
    m.power("enable")
    assert rig.state("on", 10)
    rig.stream.clear()  # the PC stops sending (the link itself stays up: STATUS keeps coming)
    rig.clock.sleep(0.6)  # past the old 250 ms fault
    st = m.status()
    assert st.state == "on" and not st.fault and np.abs(st.q - rig.hold).max() < 0.05
    quiet = m.link.health()[-1][1].quiet  # HEALTH says so
    assert quiet is not None and quiet[1] == 1
    rig.stream.set()  # the PC comes back: it carries on by itself
    rig.clock.sleep(1.0)
    st = m.status()
    assert st.state == "on" and not st.fault and np.abs(st.q - rig.hold).max() < 0.05
    quiet = m.link.health()[-1][1].quiet
    assert quiet is not None and quiet[0] == 1 and quiet[1] == 0 and quiet[2] >= 500
    rig.stream.clear()  # and now it does not come back
    rig.clock.sleep(9.0)  # well past the old 5.8 s release time
    st = m.status()
    assert st.state == "on" and not st.fault and np.abs(st.q - rig.hold).max() < 0.05, (
        st
    )  # still enabled, still where it stood
    assert rig.until(lambda: m.link.health()[-1][1].quiet[1] == 1, 2.0)
    assert "release" not in [e.get("action") for e in m.log.events("power")] and "stop" not in [
        e.get("action") for e in m.log.events("power")
    ]


def test_a_lost_uplink_is_the_hosts_stop_never_a_release_and_it_does_not_enable_again(rig):
    m = rig.m
    assert rig.state("off", 20)
    rig.hold = m.status().q.copy()
    rig.stream.set()
    m.power("enable")
    assert rig.state("on", 10)
    os.kill(rig.emu.proc.pid, signal.SIGUSR1)  # the G474's uplink goes quiet; the downlink still works
    # (status() reports "link lost" from the age alone, before the reader has decided: the loss and its stop are the log's events)
    assert rig.until(
        lambda: m.stats["losses"] >= 1 and any(e.get("why") == "link lost" for e in m.log.events("stop")), 3.0
    ), m.log.events()[-6:]
    os.kill(rig.emu.proc.pid, signal.SIGUSR1)  # it comes back: the host's explicit stop is already on the downlink
    assert rig.until(lambda: m.status().fault is None and m.status().state == "stopped", 10.0), (
        m.status().state,
        dict(m.stats),
    )
    assert m.stats["losses"] == 1  # braked and holding: not enabled again by itself
    actions = [e.get("action") for e in m.log.events("power")]
    assert "release" not in actions and actions.count("enable") == 1


def test_a_reset_g474_is_sent_its_config_again_and_comes_up_in_fault_until_released(rig):
    m = rig.m
    assert rig.state("off", 20)
    rig.hold = m.status().q.copy()
    rig.stream.set()
    m.power("enable")
    assert rig.state("on", 10)
    n = len(m.log.events("config"))
    rig.emu.command(
        "reboot 3"
    )  # a watchdog reset under a running machine: the drives are still enabled, the config is gone
    assert rig.until(lambda: len(m.log.events("config")) > n, 5.0)
    assert rig.until(
        lambda: m.status().fault is not None and "enabled at power-up" in (m.status().fault or ""), 20.0
    ), m.status()
    assert m.status().state == "fault" and set(m.status().drives) == {"on"}  # held, not let go
    assert m.qok == 0  # and no leg's q is a crank angle any more
    m.power(
        "release"
    )  # taken at once (#678): disables the drives; Enable then waits for a crank angle again (CONFIG at the landing)
    assert rig.state("off", 10)
    assert rig.until(lambda: set(m.status().drives) == {"off"}, 5.0)
