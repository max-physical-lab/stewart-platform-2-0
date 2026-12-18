"""The host half of the post-merge safety review of 324ff738: a log that cannot write never costs the stop (H-1), a stop is never swallowed by
the prefix of a write that timed out (H-2), `booting` with a drive on is not idle (M-3), the raw log never blocks the tick (M-4), an
`enable` nobody acknowledged is stopped on a loss (M-5), the release guard lives with the wire (N-1), close stops before it flags (N-4)."""

import errno
import threading
import time

import numpy as np
import pytest

from host.link import linkcore, wire
from host.link.calmodel import IDENTITY
from host.base.clock import Clock
from host.base.linkvocab import LinkError
from host.base.eventlog import EventLog, RawLog
from host.base.linkvocab import Status
from host.machine.realmachine import RealMachine
from tests.fake_g474 import FakeG474
from tests.linkkit import IDENTITY_CRC, StubPipe, machine
from tests.waiting import holds_within


class Full:
    """A file whose disk is full."""

    def write(self, data):
        raise OSError(errno.ENOSPC, "No space left on device")

    def close(self):
        pass


def primed(state="on", drives=("on",) * 6, qok=wire.QOK_ALL, pipe=None, log=None, ack=0):
    pipe = pipe or StubPipe()
    m = RealMachine(lambda: pipe, IDENTITY, Clock(), log or EventLog(), link_timeout=0.05)
    m.link.tp, m.link.lost, m.link.up = pipe, None, True
    m.link.msg = wire.StatusMsg(
        1,
        Status(np.zeros(6), np.zeros(6), state, drives, None, False, 0.0, 0.0),
        0xF00D,
        IDENTITY_CRC,
        ack=ack,
        qok=qok,
    )
    m.link.rx = m.clock.now()
    return m, pipe


def full_log(tmp_path, raw=False):
    log = EventLog(tmp_path / "ev.jsonl", raw=raw)
    log.file = Full()  # pyright: ignore[reportAttributeAccessIssue]  # Full/Slow: fault-injecting file stand-ins (the test's point)
    if raw:
        assert log.raw is not None
        log.raw.file = Full()  # pyright: ignore[reportAttributeAccessIssue]  # Full/Slow: fault-injecting file stand-ins (the test's point)
    return log


def stops(pipe):
    return [m for m in pipe.sent() if isinstance(m, wire.PowerCmd) and m.action == "stop"]


# ---- H-1: a log that cannot write ----
def test_the_logs_never_raise_count_what_they_lost_and_say_it_once(tmp_path, caplog):
    log = full_log(tmp_path, raw=True)
    for i in range(5):
        log.add("x", i=i)  # (ENOSPC: no OSError out of the safety path)
        assert log.raw is not None
        log.raw.down(b"abc")
    log.close()
    assert [e["i"] for e in log.events("x")] == list(range(5)) and log.errors == 5
    assert log.raw is not None and log.raw.errors == 1 and log.raw.dropped == 5
    assert log.health() == {"log_errors": 5, "raw_dropped": 5}
    err = caplog.text
    assert err.count("the event log cannot write") == 1 and err.count("the raw log cannot write") == 1


def test_a_loss_still_writes_the_stop_and_lets_the_pipe_go_when_the_log_is_full(tmp_path):
    m, pipe = primed("on", log=full_log(tmp_path, raw=True))
    m.log.raw.file = Full()  # type: ignore[union-attr]  # m.log.raw is typed Optional; this test's machine has a raw log
    m.supervisor.lose("no status for 80 ms")
    assert len(stops(pipe)) == 1 and pipe.closed and m.link.tp is None


def test_a_log_that_raises_whatever_the_contract_still_costs_neither_the_stop_nor_the_fd():
    class Boom(EventLog):
        def add(self, kind, **fields):
            raise OSError(errno.EIO, "gone")

    m, pipe = primed("on", log=Boom())
    with pytest.raises(OSError):
        m.supervisor.lose("x")
    assert len(stops(pipe)) == 1 and pipe.closed and m.link.tp is None  # (written first, dropped in a finally)


def test_the_reader_survives_a_reader_error_with_a_dead_log():
    class Boom(EventLog):
        def add(self, kind, **fields):
            raise OSError(errno.EIO, "gone")

    class Bad(StubPipe):
        def read(self, timeout):
            raise RuntimeError("a bug")

    pipe = Bad()
    m, _ = primed("on", pipe=pipe, log=Boom())
    m.link.connect = lambda: (_ for _ in ()).throw(LinkError("down"))  # (reconnects fail: the loop just keeps going)
    t = threading.Thread(target=m.supervisor.run, daemon=True)
    t.start()
    try:
        assert holds_within(lambda: pipe.closed) and t.is_alive()
        time.sleep(0.3)
        assert t.is_alive()  # (it did not die of the logging error)
    finally:
        m.supervisor.closing = True
        t.join(3)
    assert len(stops(pipe)) == 1


def test_a_command_is_written_before_it_is_logged(monkeypatch):
    monkeypatch.setattr(linkcore, "REPLY_TIMEOUT", 0.05)
    seen = []

    class Order(EventLog):
        def add(self, kind, **fields):
            seen.append((kind, len(pipe.written)))
            return super().add(kind, **fields)

    m, pipe = primed("on", log=Order())
    with pytest.raises(LinkError):
        m.power("stop")
    assert ("power", 1) in seen  # one frame was in the pipe when "power" was logged


# ---- H-2: a stop after the prefix of a timed-out write ----
def test_a_stop_after_a_partial_target_is_decoded_on_the_far_side():
    m, pipe = primed("on", pipe=StubPipe(partial=20))
    m.send(
        np.zeros(6), 1.0
    )  # the write times out after 20 of its 36 bytes: the link is lost, the stop goes on the same pipe
    assert m.link.lost is not None
    dec = wire.Decoder()
    got = dec.feed(b"".join(pipe.written))
    assert (
        [type(x).__name__ for x in got] == ["PowerCmd"] and got[0].action == "stop" and dec.bad == 1
    )  # the prefix was one bad frame
    assert pipe.written[-1][0] == 0  # the resync delimiter first


def test_close_and_the_operators_loss_stop_resync_too():
    m, pipe = primed("on", pipe=StubPipe(partial=20))
    with pytest.raises(Exception, match="stub"):
        m.link.write(wire.Target(1.0, np.zeros(6)))  # (a stuck write that left a prefix)
    m.close()
    assert len(stops(pipe)) == 1 and pipe.written[-1][0] == 0
    m2, pipe2 = primed("on")
    m2.link.lost, m2.link.msg = "x", m2.link.msg
    m2.power("stop")
    assert pipe2.written[-1][0] == 0 and len(stops(pipe2)) == 1


def test_the_c_decoder_reads_the_stop_after_a_cut_frame():
    from host.emu import applib as A  # compiles the firmware's codec

    stop = wire.encode(wire.PowerCmd(5, "stop"))
    cut = wire.encode(wire.Target(1.0, np.zeros(6)))[:20]
    got = A.decode(cut + b"\x00" + stop)
    assert [(g.type, g.action) for g in got.msgs] == [(wire.T_POWER, wire.ACTIONS.index("stop"))] and got.bad == 1
    assert A.decode(cut + stop).msgs == []  # (without it the stop is joined to the cut and lost)


# ---- M-3: booting with a drive on ----
def test_booting_with_a_drive_on_is_stopped_on_a_loss_and_a_close_and_without_one_it_is_idle():
    m, pipe = primed("booting", drives=("on", *("off",) * 5))
    m.supervisor.lose("x")
    assert len(stops(pipe)) == 1
    m, pipe = primed("booting", drives=("off",) * 6)
    m.supervisor.lose("x")
    assert stops(pipe) == []
    m, pipe = primed("booting", drives=("off", "on", *("off",) * 4))
    m.close()
    assert len(stops(pipe)) == 1


def test_a_g474_found_booting_with_drives_on_is_told_stop_at_connect_and_a_refusal_there_is_not_a_failed_connect():
    g = FakeG474(state="booting", cfg=IDENTITY_CRC, adopted=True)
    g.refuse["stop"] = "stop: not while booting"
    m = machine(g)
    try:
        m.open()
        assert g.powers == ["stop"] and m.log.events("stop_refused")
        m.close()
        assert g.powers[-1] == "stop"
    finally:
        g.close()


def test_config_not_sent_to_booting_g474_with_drive_on():
    """A G474 booting with drives it found on holds a config that is not ours: a CONFIG under power would make a leg jump a
    turn, so none is sent at connect (the connect is refused, naming why) nor by the runtime resend."""
    g = FakeG474(state="booting", cfg=0, adopted=True)
    m = machine(g)
    try:
        with pytest.raises(LinkError, match="not changed under power"):
            m.open()
        assert g.configs == []
    finally:
        m.close()
        g.close()
    m, pipe = primed("booting", drives=("on", *("off",) * 5))
    m.link.msg = wire.StatusMsg(
        2, Status(np.zeros(6), np.zeros(6), "booting", ("on", *("off",) * 5), None, False, 0.0, 0.0), 0xF00D, 0xBEEF
    )  # (a config that is not ours; 0 is no config at all, the dark start)
    m.link.cfg_sent = -1e9
    m.link.supervise_status(m.link.msg, m.clock.now())
    assert not m.log.events("config") and m.link.cfg_note.startswith("powered:")


# ---- M-4: the raw log is not on the tick ----
def test_the_raw_log_never_blocks_the_writer_of_frames_and_counts_what_it_dropped(tmp_path):
    release, writing = threading.Event(), threading.Event()
    stall = 5.0  # s the disk holds each write: one call that waited on it takes this long, so the loop's bound (one stall) fails on the first
    queued = 64

    class Slow:
        def write(self, data):
            writing.set()
            release.wait(stall)

        def close(self):
            pass

    raw = RawLog(tmp_path / "r", Clock(), queued=queued)
    raw.file = Slow()  # pyright: ignore[reportAttributeAccessIssue]  # Full/Slow: fault-injecting file stand-ins (the test's point)
    raw.down(b"x" * 40)
    assert writing.wait(
        stall
    )  # the writer took the first record and is held on the disk: the queue is empty, and stays unserved (#365:
    t0 = (
        time.monotonic()
    )  # without this wait, a writer scheduled between the puts took a second batch and the count depended on timing)
    for _ in range(499):
        raw.down(b"x" * 40)
    assert time.monotonic() - t0 < stall  # (a slow disk costs records, never a tick: under one stall)
    assert raw.dropped == 499 - queued  # exactly: the queue held `queued`, every later record was dropped
    release.set()
    raw.close()


def test_a_frame_is_written_to_the_pipe_before_the_raw_log_sees_it(tmp_path):
    m, pipe = primed("on", log=EventLog(tmp_path / "e", raw=True))
    seen = []
    m.log.raw.down = lambda data: seen.append(len(pipe.written))  # type: ignore[union-attr]  # m.log.raw is typed Optional; this test's machine has one
    m.send(np.zeros(6), 1.0)
    assert seen == [1]
    m.log.close()


# ---- M-5: an enable nobody acknowledged ----
def test_a_loss_after_an_enable_without_a_reply_stops_though_the_last_status_said_off(monkeypatch):
    monkeypatch.setattr(linkcore, "REPLY_TIMEOUT", 0.05)
    m, pipe = primed("off", drives=("off",) * 6)
    with pytest.raises(LinkError):
        m.power("enable")  # (STATUS flows and says off, the enable got no REPLY)
    assert m.link.lost is not None and len(stops(pipe)) == 1 and pipe.sent()[0].action == "enable"


def test_a_loss_between_an_enable_and_the_status_that_acknowledges_it_stops_and_after_the_ack_it_does_not():
    m, pipe = primed("off", drives=("off",) * 6)
    m.link.enable_seq = 7  # (written; the newest STATUS is older than it)
    m.supervisor.lose("no status for 80 ms")
    assert len(stops(pipe)) == 1
    m, pipe = primed("off", drives=("off",) * 6)
    m.link.enable_seq = 7
    assert m.link.stats["enables_acked"] == 0
    m.link.on_frame(wire.StatusMsg(2, m.link.msg.status, 0xF00D, IDENTITY_CRC, ack=7), m.clock.now())  # type: ignore[union-attr]  # m.link.msg is typed Optional; this test's link has one
    assert (
        m.link.enable_seq is None and m.link.stats["enables_acked"] == 1
    )  # (#984: the count a client tells its Enable was answered by)
    m.link.on_frame(wire.StatusMsg(3, m.link.msg.status, 0xF00D, IDENTITY_CRC, ack=7), m.clock.now())  # type: ignore[union-attr]  # m.link.msg is typed Optional; this test's link has one
    assert m.link.stats["enables_acked"] == 1  # (one Enable, counted once)
    m.supervisor.lose("no status for 80 ms")
    assert stops(pipe) == []  # off, and the enable is accounted for


# ---- N-4: close stops before it flags ----
def test_close_writes_its_stop_before_it_sets_closing():
    flags = []

    class Watch(StubPipe):
        def write(self, data):
            flags.append(m.supervisor.closing)
            super().write(data)

    m, pipe = primed("on", pipe=Watch())
    m.close()
    assert flags == [False] and len(stops(pipe)) == 1


# ---- M-2: a refused reboot is a refusal ----
def test_a_reboot_the_g474_refuses_is_a_refusal_with_its_reason():
    g = FakeG474(state="off", cfg=IDENTITY_CRC)
    g.refuse["reboot"] = "reboot: not implemented"
    m = machine(g).open()
    try:
        with pytest.raises(ValueError, match="not implemented"):
            m.power("reboot", 3)
        assert g.reboots == [3] and m.link.lost is None
    finally:
        m.close()
        g.close()
