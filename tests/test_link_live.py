"""The real link against the scripted G474 at the production timing (LINK_TIMEOUT 50 ms, the wall clock, 800 Hz STATUS and TARGETs):
no false loss under a CPU-bound thread, a silence detected in time, a deaf G474 caught, the raw log of a live run."""

import os
import subprocess
import sys
import threading
import time
from pathlib import Path

import pytest

from host.link import wire
from host.link.calmodel import IDENTITY
from host.base.clock import Clock
from host.base.linkvocab import LinkError, Unanswered
from host.emu.ptyio import FdTransport
from host.base.eventlog import EventLog
from host.base.eventlog import DOWN, UP
from host.link.linklog import replay
from host.machine.realmachine import LINK_TIMEOUT, RealMachine
from tests.linkkit import machine, make_fixture, Sender
from tests.waiting import holds_within


make = pytest.fixture(name="make")(make_fixture)


def test_the_production_timeout_is_50_ms_and_a_g474_at_800_hz_streams(make):
    """The production constants, and the stream they carry: a G474 at 800 Hz answers the host's TARGETs (the loop ends on the count, not on a
    clock). That it is never lost at the 50 ms timeout is a speed claim: the timing test below."""
    assert LINK_TIMEOUT == 0.05
    g = make(hz=800.0)
    m = machine(g, link_timeout=LINK_TIMEOUT).open()
    try:
        with Sender(m):
            assert holds_within(lambda: m.stats["status"] > 100, 120)  # hang guard
        assert m.stats["sent"] > 0 and m.stats["status"] > 100, m.stats
    finally:
        m.close()


@pytest.mark.timing  # a latency claim: at 800 Hz the G474 is no loss at the production 50 ms timeout over 1.5 s (a speed, so the quiet Mac's clock)
def test_a_g474_at_800_hz_is_no_loss_at_the_production_timeout(make):
    g = make(hz=800.0)
    m = machine(g, link_timeout=LINK_TIMEOUT).open()
    try:
        with Sender(m):
            time.sleep(1.5)
        assert m.stats["losses"] == 0 and m.status().fault is None
        assert m.stats["sent"] > 500, m.stats
    finally:
        m.close()


@pytest.mark.timing  # a latency claim: 5 link timeouts (a speed, so it runs on the quiet Mac's clock; pyproject markers)
def test_a_silent_g474_is_a_loss_within_a_few_timeouts(make):
    g = make(hz=800.0)
    m = machine(g, link_timeout=LINK_TIMEOUT).open()
    try:
        m.power("enable")
        assert holds_within(lambda: m.status().state == "on")
        t0 = time.monotonic()
        g.mute = True
        assert holds_within(lambda: m.link.lost is not None, 500 * LINK_TIMEOUT)  # hang guard: 500 link timeouts
        assert (
            time.monotonic() - t0 < 5 * LINK_TIMEOUT
        )  # 250 ms: the timeout, the reader's 50 ms period, this computer's threads
        assert holds_within(lambda: "stop" in g.powers and g.state == "stopped")
    finally:
        m.close()


@pytest.fixture
def g474_process():
    """A scripted G474 in its own process (it does not share this process's GIL, as the real one does not): its pty device."""
    proc = subprocess.Popen(
        [sys.executable, "-m", "tests.fake_g474_proc", "800"],
        stdout=subprocess.PIPE,
        text=True,
        cwd=Path(__file__).resolve().parent.parent,
    )
    assert proc.stdout is not None
    device = proc.stdout.readline().strip()
    assert device.startswith("/dev/"), device
    yield device
    proc.terminate()
    proc.wait(10)


@pytest.mark.timing  # a latency claim: the reader gets the GIL back inside the 50 ms LINK_TIMEOUT beside two burning threads (a speed: a loaded computer starves the emulator process too: "no status for 112 ms", #378; oscar's clock)
def test_a_cpu_bound_thread_in_the_host_does_not_make_the_link_lose_a_healthy_g474(g474_process):
    """GIL starvation: pure-Python loops beside the link threads (what a mode's planning does). realrun.py sets the switch interval (0.1 ms; this test holds at 0.5)
    for this; the reader gets the GIL back that fast, so the 50 ms timeout holds and no write sticks."""
    clock = Clock()
    device = g474_process
    m = RealMachine(
        lambda: FdTransport(os.open(device, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)),
        IDENTITY,
        clock,
        EventLog(clock=clock),
        link_timeout=LINK_TIMEOUT,
    ).open()
    old = sys.getswitchinterval()
    sys.setswitchinterval(5e-4)
    stop = threading.Event()

    def burn():
        x = 0
        while not stop.is_set():
            for i in range(20000):
                x += i * i

    burners = [threading.Thread(target=burn, daemon=True) for _ in range(2)]
    try:
        m.power("enable")
        assert holds_within(lambda: m.status().state == "on")
        with Sender(m) as snd:
            for b in burners:
                b.start()
            faults, end = (
                0,
                time.monotonic() + 120,
            )  # a hang guard: the loop ends on the count, not on a clock (a slow runner sends fewer in 3 s)
            while m.stats["sent"] <= 1500 and time.monotonic() < end:
                faults += m.status().state == "fault"
                time.sleep(0.001)
        stop.set()
        assert snd.errors == [] and m.stats["losses"] == 0 and faults == 0, (m.stats, faults, m.log.events("lost"))
        assert m.stats["sent"] > 1500, m.stats
    finally:
        stop.set()
        sys.setswitchinterval(old)
        m.close()


@pytest.mark.timing  # a latency claim: caught inside the G474's own USB_FAULT window (a speed, so the quiet Mac's clock)
@pytest.mark.parametrize("enabled", [True, False])
def test_a_g474_that_stops_applying_targets_is_caught_in_any_state_before_its_own_250_ms(make, enabled):
    g = make(hz=800.0, usb_fault=0.25)
    m = machine(g, link_timeout=0.5).open()
    try:
        if enabled:
            m.power("enable")
            assert holds_within(lambda: g.state == "on")
        with Sender(m):
            assert holds_within(lambda: g.tgt > 100)
            t0 = time.monotonic()
            g.deaf = True  # its USB receive hung: STATUS goes on
            assert holds_within(lambda: m.log.events("deaf"), 500 * LINK_TIMEOUT)  # hang guard
            assert time.monotonic() - t0 < g.usb_fault  # caught before the window the firmware gives it ends
        ev = m.log.events("deaf")[0]
        assert ev["sent"] >= 16 and holds_within(lambda: m.link.lost is not None)
        st = m.status()
        assert st.state == "fault" and "hears nothing" in (st.fault or "")
        with pytest.raises(LinkError):
            m.power("enable")  # never enabled through a G474 that does not hear
    finally:
        m.close()


def test_a_command_the_g474_does_not_process_is_told_apart_from_a_lost_reply(make):
    g = make(hz=400.0)
    m = machine(g, link_timeout=2.0).open()
    try:
        g.deaf = True
        with pytest.raises(
            Unanswered, match="no reply.*never processed"
        ):  # (STATUS flowed: realsession.py reprobe tells it apart; the note says which)
            m.power("enable")
        assert "never processed" in m.log.events("no_reply")[0]["note"] and m.link.lost
    finally:
        m.close()
    g2 = make(hz=400.0)
    m2 = machine(g2, link_timeout=2.0).open()
    try:
        g2.refuse["enable"] = "enable: x"
        orig_put = g2._put
        g2._put = lambda msg: (
            None if isinstance(msg, wire.Reply) else orig_put(msg)
        )  # processed (ack) but the REPLY is lost
        with pytest.raises(LinkError, match="no reply"):
            m2.power("enable")
        assert "REPLY did not arrive" in m2.log.events("no_reply")[0]["note"]
    finally:
        m2.close()


def test_the_raw_log_of_a_live_run_holds_every_target_sent_and_the_status_stream(make, tmp_path):
    g = make(hz=800.0)
    clock_log = EventLog(tmp_path / "link.jsonl", raw=True)
    m = machine(g, link_timeout=0.5, log=clock_log).open()
    try:
        with Sender(m):
            assert holds_within(
                lambda: m.stats["sent"] > 100, 60
            )  # wait on the count, not a window: a stalled host sends less per second
        sent = m.stats["sent"]
        failed = sum(
            1 for e in m.log.events("lost") if e["why"].startswith("write:")
        )  # a TARGET whose write failed is in the raw log, not in sent
    finally:
        m.close()
    got = list(replay(tmp_path / "link.jsonl.raw"))
    downs = [x for _, d, x in got if d == DOWN]
    ups = [x for _, d, x in got if d == UP]
    assert sum(isinstance(x, wire.Target) for x in downs) == sent + failed and sent > 100
    assert any(
        isinstance(x, wire.ConfigCmd) for x in downs
    )  # (the fake starts with another CRC: the CONFIG is in the log, too)
    assert sum(isinstance(x, wire.StatusMsg) for x in ups) == m.stats["status"] > 100
