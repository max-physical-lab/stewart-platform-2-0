"""The real link's safety rules (host/machine/realmachine.py, linksup.py, linkcore.py), one rule a test: CONFIG never reaches a powered G474, a
machine found on is stopped, no pose that is not a pose is written, the gates on send and power, the loss paths, the close.
Against the scripted G474 (tests/fake_g474.py) or, for the unit gates, a stub pipe (tests/linkkit.py)."""

import time

import numpy as np
import pytest

from host.link import wire
from host.link.calmodel import IDENTITY, Calib
from host.base.fdwrite import WRITE_TIMEOUT
from host.base.clock import Clock
from host.base.linkvocab import LinkError
from host.base.eventlog import EventLog
from host.base.linkvocab import Status
from host.machine.realmachine import RealMachine
from tests.linkkit import IDENTITY_CRC, machine, make_fixture, StubPipe
from tests.waiting import holds_within


PATIENT = 0.05  # link s per wall s, for the tests that wait for the G474's answer and not for a speed (#378)


make = pytest.fixture(name="make")(make_fixture)


def primed(state="on", cfg=None, pipe=None, link_timeout=0.05):
    """A RealMachine in the middle of a healthy connection to a stub pipe (no thread): for the gates."""
    pipe = pipe or StubPipe()
    m = RealMachine(lambda: pipe, IDENTITY, Clock(), EventLog(), link_timeout=link_timeout)
    m.link.tp, m.link.lost, m.link.up = pipe, None, True
    st = Status(np.zeros(6), np.zeros(6), state, ("on",) * 6, None, False, 0.0, 0.0)
    m.link.msg = wire.StatusMsg(1, st, 0xF00D, IDENTITY_CRC if cfg is None else cfg)
    m.link.rx = m.clock.now()
    return m, pipe


# ---- 1. CONFIG under power ----
@pytest.mark.parametrize("state", ["on", "enabling", "stopped", "fault"])
def test_config_is_never_sent_to_a_powered_g474_the_host_refuses_to_connect(make, state):
    g = make(
        state=state, cfg=0xBAD
    )  # (the host was killed with the drives holding, and the calibration's turns were edited)
    m = machine(g)
    with pytest.raises(LinkError, match="not changed under power") as e:
        m.open()
    assert state in str(e.value) and "power-cycle" in str(e.value)
    time.sleep(0.1)
    assert g.configs == [] and g.targets == [] and g.powers == []  # nothing at all was sent to it
    assert m.log.events("open_failed") and m.link.tp is None


@pytest.mark.parametrize("state", ["off", "booting"])
def test_config_goes_to_an_off_or_booting_g474_after_its_first_status(make, state):
    g = make(state=state, cfg=0xBAD)
    m = machine(g).open()
    try:
        assert len(g.configs) == 1 and g.cfg == m.expect != 0xBAD
        kinds = [e["kind"] for e in m.log.events()]
        assert kinds.index("state") < kinds.index("config") < kinds.index("up")
    finally:
        m.close()


def test_a_config_that_already_matches_is_not_sent_at_all(make):
    g = make(state="off", cfg=IDENTITY_CRC)
    m = machine(g).open()
    try:
        assert g.configs == []
    finally:
        m.close()


def test_a_refused_config_reason_is_in_the_connect_error_and_the_log(make):
    g = make(state="off", cfg=0xBAD)
    g.refuse_config = "legmap: address 3 has no drive on the bus"
    m = machine(g)
    with pytest.raises(LinkError, match="refused our config: legmap: address 3 has no drive"):
        m.open()
    assert "address 3" in m.log.events("connect_refused")[0]["why"]


def test_the_config_the_g474_accepted_but_does_not_report_is_a_refusal_too(make, monkeypatch):
    import host.link.linksup as linksup

    monkeypatch.setattr(linksup, "CONNECT_TIMEOUT", 0.4)
    g = make(state="off", cfg=0xBAD)
    g.sticky_cfg = True  # it says ok and keeps holding another CRC
    with pytest.raises(LinkError, match="accepted our config but reports CRC"):
        machine(g).open()


# ---- 9. found on: stop, never resume ----
def test_a_machine_found_on_at_connect_is_stopped_and_never_resumed(make):
    g = make(state="on", cfg=IDENTITY_CRC)
    m = machine(g).open()
    try:
        assert holds_within(lambda: g.state == "stopped")
        time.sleep(0.3)
        assert (
            g.powers == ["stop"]
            and m.status().state == "stopped"
            and m.log.events("stop")[0]["why"].startswith("found on")
        )
    finally:
        m.close()


def test_reconnecting_to_a_machine_still_on_after_a_short_loss_stops_it(make):
    g = make(state="off")
    m = machine(g, link_timeout=0.3).open()
    try:
        m.power("enable")
        assert holds_within(lambda: g.state == "on")
        g.deaf = True  # the stop that the loss sends is not heard: the machine stays on
        m.supervisor.lose("test: a short loss")
        time.sleep(0.05)
        g.deaf = False
        assert holds_within(lambda: m.stats["reconnects"] == 1 and m.link.lost is None, 10)
        assert g.state == "stopped" and g.powers == [
            "enable",
            "stop",
        ]  # the stop is the handshake's; nothing enabled it again
    finally:
        m.close()


def test_replies_nobody_waits_for_do_not_pile_up(make):
    g = make(state="off")
    m = machine(g, link_timeout=2.0, scale=PATIENT).open()
    try:
        for i in range(3):
            g.cfg = 0  # it reset: the runtime resend, whose REPLY nobody collects
            assert holds_within(
                lambda i=i: (
                    len(m.log.events("config_reply")) == i + 1 and m.link.msg is not None and m.link.msg.cfg == m.expect
                )
            )
        m.power("enable")
        m.power("stop")
        time.sleep(0.1)
        assert m.link.replies == {} and m.link.waiting == set() and len(m.log.events("config_reply")) >= 3
    finally:
        m.close()


# ---- 5. a pose is a pose ----
def test_a_crank_angle_that_is_not_a_pose_is_never_written_in_any_state():
    bad = [np.full(6, np.nan), np.array([0, 0, 0, 0, 0, 9.0]), np.array([0, 0, 0, 0, np.inf, 0]), np.zeros(5)]
    m, pipe = primed("off")
    for q in bad:
        m.send(q, 1.0)  # (the host follows the encoders while it is not driving: dropped and counted, not an exception)
    assert m.stats["bad_q"] == 4 and pipe.sent() == []
    m.send(np.full(6, 0.01), 1.0)
    assert len(pipe.sent()) == 1 and isinstance(pipe.sent()[0], wire.Target)
    m, pipe = primed("on")
    for q in bad:
        with pytest.raises(ValueError, match="not a pose"):
            m.send(q, 1.0)
    assert pipe.sent() == []


# ---- the gates on send and power ----
def test_send_is_gated_by_a_stale_status_a_foreign_config_and_a_lost_link_even_with_lost_unset():
    m, pipe = primed("on")
    assert m.link.msg is not None
    m.link.rx = m.clock.now() - 1.0  # stale, and the watchdog has not judged yet (lost is None)
    m.send(np.zeros(6), 1.0)
    m.link.rx = m.clock.now()
    m.link.msg = wire.StatusMsg(2, m.link.msg.status, 0xF00D, 0x1234)  # another config
    m.send(np.zeros(6), 1.0)
    m.link.msg = wire.StatusMsg(3, m.link.msg.status, 0xF00D, IDENTITY_CRC)
    m.link.lost = "x"
    m.send(np.zeros(6), 1.0)
    assert pipe.sent() == [] and m.stats["dropped"] == 3 and m.stats["sent"] == 0
    m.link.lost = None
    m.send(np.zeros(6), 1.0)
    assert m.stats["sent"] == 1


def test_enable_needs_a_live_link_a_matching_config_and_a_fresh_status():
    m, pipe = primed("off")
    assert m.link.msg is not None
    m.link.rx = m.clock.now() - 1.0
    with pytest.raises(LinkError, match="ms old"):
        m.power("enable")
    m.link.rx = m.clock.now()
    m.link.msg = wire.StatusMsg(2, m.link.msg.status, 0xF00D, 0x1234)
    with pytest.raises(LinkError, match="does not hold our config"):
        m.power("release")
    m.link.msg = wire.StatusMsg(3, m.link.msg.status, 0xF00D, IDENTITY_CRC)
    m.link.deaf, m.link.trouble = True, "tgt stands still"
    with pytest.raises(LinkError, match="not applying our TARGETs"):
        m.power("clear")
    m.link.deaf, m.link.lost = False, "link lost"
    with pytest.raises(LinkError, match="link is down"):
        m.power("enable")
    assert pipe.sent() == []


def test_stop_goes_out_while_lost_as_long_as_a_pipe_is_open_and_is_an_error_without_one():
    m, pipe = primed("on")
    m.link.lost = "no status for 60 ms"
    m.power("stop")  # (no answer is waited for)
    assert [x.action for x in pipe.sent() if isinstance(x, wire.PowerCmd)] == ["stop"]
    m.link.tp = None
    with pytest.raises(LinkError, match="no pipe"):
        m.power("stop")


# ---- loss paths ----
def test_a_write_that_fails_is_a_loss_and_the_stop_attempt_is_logged():
    write_delay = WRITE_TIMEOUT  # a lost write costs the real write timeout (host/link/linkio.py): the budget the stop path is measured in
    m, pipe = primed("on", pipe=StubPipe(fail_writes=True, write_delay=write_delay))
    m.send(np.zeros(6), 1.0)
    assert m.link.lost and "write" in m.link.lost
    assert m.log.events("lost") and m.log.events("stop_failed") and pipe.closed


@pytest.mark.timing  # a latency claim: the stop attempt after a lost write costs no more than a few write timeouts (a speed; oscar's clock)
def test_a_write_that_fails_costs_the_stop_path_20_write_timeouts_at_most():
    m, _ = primed("on", pipe=StubPipe(fail_writes=True, write_delay=WRITE_TIMEOUT))
    t0 = time.monotonic()
    m.send(np.zeros(6), 1.0)
    # the failing write costs one write timeout, the stop attempt one more: 20 of them (100 ms) is far under a 200 ms stop-path wait
    assert time.monotonic() - t0 < 20 * WRITE_TIMEOUT and m.link.lost


def test_close_stops_what_runs_never_releases_and_survives_a_dead_pipe():
    for state, stops in (("on", 1), ("enabling", 1), ("off", 0), ("stopped", 0)):
        m, pipe = primed(state)
        m.close()
        acts = [x.action for x in pipe.sent() if isinstance(x, wire.PowerCmd)]
        assert acts == ["stop"] * stops, state
    m, pipe = primed("on", pipe=StubPipe(fail_writes=True))
    m.close()
    assert [e["kind"] for e in m.log.ring if e["kind"] == "stop_failed"] == [
        "stop_failed"
    ]  # (the log is closed: the ring remains)


def test_a_stream_that_does_not_parse_is_a_loss_counted_per_connection():
    junk = [b"\x01\x02\x03 garbage \x00" * 5] * 40
    m, pipe = primed("off", pipe=StubPipe(reads=junk))
    m.link.stats["status"] = 10_000  # (earlier connections' good frames must not excuse this one)
    m.link.conn_status = 0
    for _ in range(5):
        m.supervisor.watch()
    assert m.link.lost and "does not parse" in m.link.lost


def _backlog_read_after_a_stall():
    """A machine whose host stalled half a second with 40 STATUS frames waiting in the pipe, after the watch read them: (machine, the stale rx)."""
    st = Status(np.zeros(6), np.zeros(6), "on", ("on",) * 6, None, False, 0.0, 0.0)
    frames = [wire.encode(wire.StatusMsg(i, st, 0xF00D, IDENTITY_CRC)) for i in range(40)]
    m, _ = primed("on", pipe=StubPipe(reads=[b"".join(frames[:20]), b"".join(frames[20:])]))
    stale = m.link.rx = m.clock.now() - 0.5  # the host stalled for half a second; the frames waited in the pipe
    m.supervisor.watch()
    return m, stale


def test_a_backlog_read_after_a_stall_is_not_a_silent_g474():
    m, stale = _backlog_read_after_a_stall()
    assert m.link.lost is None and m.stats["status"] == 40
    assert m.link.rx > stale  # the read took the frames: their time is the reading's


@pytest.mark.timing  # a latency claim: when the watch ends the last reading is under 50 ms old, so the link is fresh at once (a speed; oscar's clock)
def test_a_backlog_read_after_a_stall_is_fresh_within_50_ms():
    m, _ = _backlog_read_after_a_stall()
    assert m.clock.now() - m.link.rx < 0.05


def test_an_exception_in_the_reader_is_a_loss_with_a_traceback_then_a_reconnect(make):
    g = make(state="off")
    m = machine(g, link_timeout=0.5).open()
    try:
        real, calls = m.link.pump, []

        def bad(timeout):
            calls.append(1)
            if len(calls) == 3:
                raise RuntimeError("boom")
            return real(timeout)

        m.link.pump = bad
        assert holds_within(lambda: m.log.events("reader_error"))
        assert "boom" in m.log.events("reader_error")[0]["tb"] and m.log.events("lost")
        assert holds_within(lambda: m.stats["reconnects"] == 1 and m.link.lost is None, 10)  # the reader thread lived
    finally:
        m.close()


def test_a_failed_open_closes_the_log_file(make, tmp_path, monkeypatch):
    import host.link.linksup as linksup

    monkeypatch.setattr(linksup, "CONNECT_TIMEOUT", 0.3)
    g = make(state="off", mute=True)
    log = EventLog(tmp_path / "l.jsonl", raw=True)
    with pytest.raises(LinkError, match="sent nothing"):
        machine(g, log=log).open()
    assert log.file is None and log.raw is not None and log.raw.file is None


def test_the_expected_firmware_hash_is_enforced_when_the_calibration_names_one(make):
    calib = Calib(IDENTITY.legmap, IDENTITY.sign, IDENTITY.turns, IDENTITY.zero, {"fw": "0xBEEF"})
    assert calib.expected_fw == 0xBEEF
    g = make(state="off", fw=0xF00D)
    with pytest.raises(LinkError, match="runs firmware 0x0000f00d, the calibration expects 0x0000beef"):
        machine(g, calib).open()
    g2 = make(state="off", fw=0xBEEF)
    m = machine(g2, calib).open()
    m.close()
    m3 = machine(make(state="off", fw=0x1234)).open()  # no hash named: logged only
    assert m3.log.events("firmware")[0]["expected"] is None
    m3.close()


def test_a_port_that_cannot_be_opened_keeps_its_type_through_the_handshake_wrap():
    """The open that failed before any pipe existed (a locked port, a node that is gone) reaches the relink as PortOpenError with its `busy` and
    `gone`, so the relink paces it as the free try it was (host/served/relink.py cause_of); any other OSError stays a plain LinkError."""
    from host.link.linkio import PortUnavailable
    from host.base.clock import Clock
    from host.base.linkvocab import LinkError, PortOpenError
    from host.base.eventlog import EventLog
    from host.link.calmodel import IDENTITY
    from host.machine.realmachine import RealMachine

    def machine(exc):
        def connect():
            raise exc

        clock = Clock()
        return RealMachine(connect, IDENTITY, clock, EventLog(clock=clock), link_timeout=0.5)

    with pytest.raises(PortOpenError) as e:
        machine(PortUnavailable("locked", busy=True)).open()
    assert e.value.busy and not e.value.gone and "cannot open the device: locked" in str(e.value)
    with pytest.raises(PortOpenError) as e:
        machine(PortUnavailable("no node", gone=True)).open()
    assert e.value.gone and not e.value.busy
    with pytest.raises(LinkError) as e2:
        machine(FileNotFoundError("factory")).open()
    assert not isinstance(e2.value, PortOpenError)
