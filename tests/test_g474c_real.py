"""The C firmware behind the rtcore daemon's link (host/rtclient/machine.py RtMachine over sp2-daemon), end to end over a pty: the host's bytes go through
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
from host.base.eventlog import EventLog
from host.rtclient.machine import RtMachine
from host.rtclient.env import Binary
from tests.rtstub import sp2_daemon_binary
from tests.emufix import powered

SCALE = float(os.environ.get("SP2_EMU_SCALE", "0.1"))  # link seconds per wall second: the C world is Python-stepped
TIMEOUT = 0.5  # link s without a STATUS that is a loss
DEAF_FRAMES = (
    16  # TARGETs written during a stall that make a G474 deaf (the daemon has no deaf check of its own yet: #1561)
)


class Rig:
    def __init__(self):
        self.emu = launch(timescale=SCALE, **powered({"plant": "crude"}))
        assert self.emu.clock is not None  # launch() made it: the emulator's link time, the one its world follows
        self.clock = self.emu.clock
        daemon = sp2_daemon_binary()
        self.m = RtMachine(
            self.emu.device,
            self.emu.calib,
            Binary("env", daemon, present=True),
            clock=self.clock,
            log=EventLog(clock=self.clock),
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


def test_a_stream_back_before_the_g474_reports_its_hold_is_no_deafness(rig):
    """SC3 (#1199): the G474 begins its hold 250 ms into a host silence and says so in its next HEALTH (10 Hz). A stream that comes back
    before that HEALTH is refused, so the G474's TARGET count stands: that is the hold's, not a deaf USB receive, and the link stays up
    until the HEALTH tells the host of the hold."""
    m = rig.m
    assert rig.state("off", 20)
    rig.hold = m.status().q.copy()
    rig.stream.set()
    m.power("enable")
    assert rig.state("on", 10)
    assert rig.until(lambda: bool(m.health()), 2.0)
    seen = m.health()[-1][1]
    assert rig.until(lambda: m.health()[-1][1] is not seen, 1.0)
    rig.stream.clear()  # right after a HEALTH: the next ones are made about 0.1, 0.2 and 0.3 s on, the hold at 0.25
    rig.clock.sleep(0.27)
    assert m.motion_hold() is None  # (the hold has begun; no HEALTH has said so yet)
    for _ in range(3 * DEAF_FRAMES):  # the stream comes back, faster than the G474's next HEALTH
        m.send(rig.hold, rig.clock.now())
    assert rig.until(lambda: m.motion_hold() is not None, 1.0)  # the HEALTH told the host of the hold
    assert m.lost is None and m.stats["losses"] == 0 and not m.log.events("deaf"), (m.lost, m.link.trouble)


def _held_where_it_stood(rig) -> None:
    """The G474 still on, with no fault, every leg where the hold found it."""
    st = rig.m.status()
    assert st.state == "on" and not st.fault and np.abs(st.q - rig.hold).max() < 0.05, st


def test_a_silent_pc_is_a_hold_however_long_and_never_a_release(rig):
    """#945: a stall of the PC is not a fault: past 250 ms the G474 holds (host_quiet). SC3 (#1199): the stream coming back does not end it (its
    TARGETs are refused, and are no deafness); the host's MOTION does. A silence that never ends stays a hold (#953: no timer lets the drives
    go), and the host sent no stop or release of its own."""
    m = rig.m
    assert rig.state("off", 20)
    rig.hold = m.status().q.copy()
    rig.stream.set()
    m.power("enable")
    assert rig.state("on", 10)
    rig.stream.clear()  # the PC stops sending (the link itself stays up: STATUS keeps coming)
    rig.clock.sleep(0.6)  # past the old 250 ms fault
    _held_where_it_stood(rig)
    quiet = m.link.health()[-1][1].quiet  # HEALTH says so
    assert quiet is not None and quiet[1] == 1
    rig.stream.set()  # the PC comes back: its stream does not end the hold
    rig.clock.sleep(1.0)
    _held_where_it_stood(rig)
    quiet = m.link.health()[-1][1].quiet
    assert quiet is not None and quiet[0] == 1 and quiet[1] == 1, quiet  # still the one hold
    assert m.lost is None and not m.link.deaf and m.motion_hold() == 1  # its TARGETs were not written: no deafness
    assert (
        m.stats.get("dropped_held", 0) > 0
    )  # (the stream's TARGETs were dropped at the link, not written into the hold)
    m.resume_motion()  # the host's explicit request for a new motion ends it
    assert m.motion_hold() is None
    assert rig.until(lambda: m.link.health()[-1][1].quiet[1] == 0, 2.0)
    _held_where_it_stood(rig)
    quiet = m.link.health()[-1][1].quiet
    assert quiet[0] == 1 and quiet[2] >= 1500, quiet  # one hold, ended by the MOTION: 0.6 s silent + 1.0 s refused
    rig.stream.clear()  # and now it does not come back
    rig.clock.sleep(9.0)  # well past the old 5.8 s release time
    _held_where_it_stood(rig)  # still enabled, still where it stood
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
