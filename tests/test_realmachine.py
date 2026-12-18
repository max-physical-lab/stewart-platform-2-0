"""The real link's supervision (host/machine/realmachine.py) against a scripted G474 on a pty (tests/fake_g474.py): connect and
configure, the Machine calls, a refusal as the simulator's ValueError, and what a lost link does. No simulator is loaded;
the whole stack with the simulated G474 is tests/test_real_emu.py."""

import time
import os
from contextlib import closing

import numpy as np
import pytest

from host.link import wire
from host.link.calmodel import IDENTITY, Calib
from host.link.linkio import SerialTransport
from host.base.clock import Clock
from host.base.linkvocab import LinkError
from host.base.eventlog import EventLog
from host.machine.realmachine import RealMachine
from host.rules import zeros
from tests.waiting import holds_within
from tests.fake_g474 import FakeG474

TIMEOUT = 0.5  # s of silence that is a loss: generous, a loaded computer's threads wait


@pytest.fixture
def fake():
    g = FakeG474()
    yield g
    g.close()


def _machine(fake, calib=IDENTITY, **kw):
    clock = Clock()
    return RealMachine(
        fake.connect, calib, clock, EventLog(clock=clock), link_timeout=kw.pop("link_timeout", TIMEOUT), **kw
    )


def test_open_sends_the_calibrations_config_and_waits_for_a_status_that_holds_it(fake):
    calib = Calib((2, 1, 3, 4, 5, 6), (1, -1, 1, -1, 1, -1), (0, 1, -2, 0, 0, 3), (0.0,) * 6)
    m = _machine(fake, calib).open()
    try:
        assert (
            fake.configs[-1].addr == calib.legmap
            and fake.configs[-1].sign == calib.sign
            and fake.configs[-1].turns == calib.turns
        )
        assert fake.cfg == calib.config().crc == m.expect
        st = m.status()
        assert st.state == "off" and st.fault is None and m.link.fw == 0xF00D
        kinds = [e["kind"] for e in m.log.events()]
        assert kinds[0] == "connect" and kinds.index("firmware") < kinds.index("config") < kinds.index(
            "up"
        )  # (the config only after a STATUS)
    finally:
        m.close()


def test_open_fails_with_a_reason_when_the_device_is_not_there_or_says_nothing(fake):
    quiet = FakeG474(mute=True)
    try:
        with pytest.raises(LinkError, match="sent nothing"):
            _machine(quiet).open()
    finally:
        quiet.close()
    with pytest.raises(LinkError, match="cannot open"):
        _machine(quiet).open()


def test_send_writes_a_target_with_the_hosts_tag_and_power_is_answered_or_refused(fake):
    m = _machine(fake).open()
    try:
        m.power("enable")
        assert holds_within(lambda: m.status().state == "on")
        q = np.array([0.1, 0.2, -0.1, 0.0, 0.05, -0.3])
        m.send(q, 12.5)
        assert holds_within(lambda: fake.targets and fake.targets[-1].tag == 12.5)
        assert np.abs(fake.targets[-1].q - q).max() < 3e-8
        fake.refuse["release"] = "release: the platform is moving (stop, let it come to rest)"
        with pytest.raises(ValueError, match="platform is moving"):
            m.power("release")
        with pytest.raises(ValueError, match="one of enable, release, stop, clear, reboot"):
            m.power("explode")
        with pytest.raises(ValueError, match="not a pose"):
            m.send(np.array([np.nan] * 6))  # never NaN to a powered machine
        m.power("stop")
        assert holds_within(lambda: m.status().state == "stopped")
    finally:
        m.close()


def test_silence_is_a_loss_the_host_stops_the_drives_reports_a_fault_and_reconnects(fake):
    m = _machine(fake, link_timeout=0.15).open()
    try:
        m.power("enable")
        assert holds_within(lambda: m.status().state == "on")
        fake.mute = True  # the G474's uplink goes quiet; the downlink still works
        assert holds_within(lambda: m.status().state == "fault", 5)
        st = m.status()
        assert st.fault and "link lost" in st.fault and "last said on" in st.fault and not st.clearable
        assert holds_within(
            lambda: "stop" in fake.powers and fake.state == "stopped"
        )  # the explicit stop got there: braked, holding
        assert "release" not in fake.powers and "stop" in [e["kind"] for e in m.log.events()]
        sent = m.stats["sent"]
        m.send(np.zeros(6), 1.0)
        assert m.stats["sent"] == sent and m.stats["dropped"] > 0  # nothing is written to a lost link
        with pytest.raises(LinkError, match="link is down"):
            m.power("enable")
        with pytest.raises(
            LinkError, match="not sent.*cannot be confirmed"
        ):  # (a release is no done thing while nobody answers)
            m.power("release")
        fake.mute = False  # it comes back
        assert holds_within(lambda: m.status().fault is None, 10)
        assert (
            m.status().state == "stopped" and m.stats["reconnects"] == 1 and m.stats["losses"] == 1
        )  # not enabled again by itself
        assert [e["kind"] for e in m.log.events() if e["kind"] in ("lost", "up")][-2:] == ["lost", "up"]
    finally:
        m.close()


def test_a_g474_that_goes_away_leaves_a_fault_status_never_an_exception(fake):
    m = _machine(fake, link_timeout=0.15).open()
    m.power("enable")
    assert holds_within(lambda: m.status().state == "on")
    fake.close()  # the device vanishes
    assert holds_within(lambda: m.status().state == "fault", 5)
    for _ in range(50):  # the host keeps ticking against it
        st = m.status()
        m.send(np.zeros(6), 1.0)
        assert st.state == "fault" and st.fault and "link lost" in st.fault
        time.sleep(0.01)
    assert holds_within(lambda: m.log.events("reconnect_failed"), 10)
    m.close()  # (closing a lost link does not raise)


def test_a_g474_that_reset_is_sent_the_config_again_and_held_fault_until_it_has_it(fake):
    m = _machine(fake).open()
    try:
        n = len(fake.configs)
        fake.cfg = 0  # it reset: forgot
        assert holds_within(lambda: len(fake.configs) > n and m.status().fault is None)
        assert fake.cfg == m.expect and m.stats["dropped"] >= 0
    finally:
        m.close()


def test_a_quiet_stream_of_garbage_is_not_a_machine(fake):
    fake.close()
    import os

    from host.emu.ptyio import FdTransport

    master, slave = os.openpty()
    import tty

    tty.setraw(slave)
    path = os.ttyname(slave)
    stop = False

    def noise():
        while not stop:
            try:
                os.write(master, b"\x01\x02\x03 garbage \x00" * 5)
            except OSError:
                return
            time.sleep(0.001)

    import threading

    th = threading.Thread(target=noise, daemon=True)
    th.start()
    m = RealMachine(
        lambda: FdTransport(os.open(path, os.O_RDWR | os.O_NOCTTY)), IDENTITY, Clock(), link_timeout=TIMEOUT
    )
    with pytest.raises(LinkError):
        m.open()
    stop = True
    th.join(1)
    os.close(master)
    os.close(slave)


def test_an_injected_zeros_doubt_refuses_enable_as_a_real_one_before_the_link_is_touched(fake):
    """The Enable gate reads the zeros' refusal before any link: an injected doubt refuses with the real doubt's text and is lifted only by its clear."""
    m = _machine(fake)  # (not opened: the refusal is the first thing Enable reads)
    m.zeros_injected = zeros.Zeros(zeros.DOUBTED, reason=zeros.INJECTED, kind=zeros.INJECTED).refusal()
    with pytest.raises(ValueError, match=r"enable: enable refused: zeros doubted \(injected\)"):
        m.power("enable")
    m.zeros_injected = None


@pytest.mark.parametrize("cut", [False, True], ids=["whole", "partial-at-open"])
def test_the_same_link_over_pyserial(cut):
    """#1173: a clean stream has no bad frames. A port opened mid-frame loses just that frame."""
    clock = Clock()
    with closing(FakeG474(mute=True)) as fake:
        # pyserial flushes unread input on open. Start the sender only after opening the port,
        # with either a clean boundary or the known suffix of one frame before the first STATUS.
        def connect():
            tp = SerialTransport(fake.device)
            if cut:
                tail = wire.encode(wire.MpwrState(True, 10, 0))[5:]
                assert os.write(fake.master, tail) == len(tail)
            fake.mute = False
            return tp

        with closing(RealMachine(connect, IDENTITY, clock, EventLog(clock=clock), link_timeout=TIMEOUT).open()) as m:
            m.power("enable")
            assert holds_within(lambda: m.status().state == "on")
            m.send(np.full(6, 0.01), 3.0)
            assert holds_within(lambda: fake.targets and abs(fake.targets[-1].tag - 3.0) < 1e-9)
            assert wire.STATES.index(m.status().state) >= 0
            assert m.stats["bad"] == int(cut), m.link.dec.last_error
