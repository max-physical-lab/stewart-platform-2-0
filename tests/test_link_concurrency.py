"""Concurrency guarantees for LinkCore.stats, sent_times, and RawLog.dropped (N2, N7, N10)."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import numpy as np

from host.base import eventlog
from host.link import calmodel, linkcore, linkwatch, wire
from host.base.linkvocab import LinkClosed
from host.link.linkio import Transport
from host.base.clock import Clock
from host.base.eventlog import EventLog
from host.link.linkwatch import LinkWatch
from host.base.linkvocab import Status
from host.machine.realmachine import RealMachine

# A writer waits out another thread's write this long (RealMachine.lock_wait): the 80 ms budget is test_link_write_budget.py's claim. These tests
# check that concurrent writers and readers never race and lose nothing, which is not a claim about how long a holder may hold the lock on a
# loaded computer, so the wait is set beyond any load here (the link_timeout=0.5 these tests already use is the same choice).
WRITE_WAIT_UNDER_LOAD = 5.0


class _LiveStatusTransport(Transport):
    """Streams valid STATUS frames with cycling acks so pump/on_frame exercises rtt.fields() key inserts and reconnects."""

    def __init__(self, cfg_crc: int, clock: Clock, drop_after: int | None = None, hold_tgt: bool = False):
        self.cfg_crc = cfg_crc
        self.clock = clock
        self.drop_after = drop_after
        self.hold_tgt = hold_tgt
        self.seq = 0
        self.ack = 0
        self.closed = False

    def read(self, timeout: float) -> bytes:
        if self.closed or timeout == 0.0:
            return b""
        if self.drop_after is not None and self.seq >= self.drop_after:
            raise LinkClosed("simulated disconnect")
        self.seq = (self.seq + 1) & 0xFFFF
        now = self.clock.now()
        st = Status(np.zeros(wire.N), np.full(wire.N, now), "off", ("off",) * wire.N, None, False, now, 0.0)
        tgt = 0 if self.hold_tgt else self.seq
        msg = wire.StatusMsg(self.seq, st, 0xF00D, self.cfg_crc, qok=(1 << wire.N) - 1, tgt=tgt, ack=self.ack)
        time.sleep(0.0005)
        return wire.encode(msg)

    def write(self, data: bytes) -> None:
        dec = wire.Decoder()
        for m in dec.feed(data):
            if isinstance(m, (wire.PowerCmd, wire.ConfigCmd, wire.OriginCmd)):
                self.ack = m.seq

    def close(self) -> None:
        self.closed = True


def test_linkcore_stats_snapshot_handles_concurrent_writes_and_key_inserts(monkeypatch):
    """N2: concurrent write-stall counter updates, rtt key inserts, and repeated LinkWatch snapshots never race or lose updates."""
    monkeypatch.setattr(linkcore, "WRITE_STALL_S", 0.0)
    monkeypatch.setattr(linkwatch, "SNAP_GAP", 0.0)
    clock = Clock()
    cfg_crc = calmodel.IDENTITY.config().crc
    log = EventLog(clock=clock)
    watch_errors: list[dict] = []
    log.observer = lambda ev: watch_errors.append(ev) if ev.get("kind") == "linkwatch_error" else None
    tp = _LiveStatusTransport(cfg_crc, clock)
    m = RealMachine(lambda: tp, calmodel.IDENTITY, clock, log, link_timeout=0.5)
    m.lock_wait = WRITE_WAIT_UNDER_LOAD
    m.open()
    errors: list[BaseException] = []
    done = threading.Event()
    n_writers, per_writer = 3, 25

    def writer(wid: int) -> None:
        try:
            for k in range(per_writer):
                seq = (wid * 100 + k + 1) & 0xFFFF
                m.link.write(wire.PowerCmd(seq, "stop"))
                time.sleep(0.0005)
        except BaseException as e:
            errors.append(e)

    def reader() -> None:
        try:
            while not done.is_set():
                snap = m.stats
                assert isinstance(snap["write_stall_n"], int)
                m.link.watch.snapshot("test")
        except BaseException as e:
            errors.append(e)

    try:
        rt = threading.Thread(target=reader)
        wt = [threading.Thread(target=writer, args=(i,)) for i in range(n_writers)]
        rt.start()
        for t in wt:
            t.start()
        for t in wt:
            t.join(10.0)
            assert not t.is_alive()
        done.set()
        rt.join(10.0)
        assert not rt.is_alive()
    finally:
        m.close(stop=False)

    assert not errors
    assert not watch_errors
    assert log.events("fault_snapshot")
    snap = m.stats
    assert snap["write_stall_n"] == n_writers * per_writer
    assert snap["status"] > 0
    assert "rtt_n" in snap and snap["rtt_n"] > 0
    assert m.link.watch.snaps > 1


def test_sent_times_concurrent_append_clear_and_check_heard(monkeypatch):
    """N10: concurrent TARGET sends (append), reconnects (clear), and check_heard() sent_times iteration never raise."""
    monkeypatch.setattr("host.link.linksup.RECONNECT", (0.005, 0.01))
    monkeypatch.setattr(linkcore, "DEAF_STALL", 0.0)
    monkeypatch.setattr(linkcore, "DEAF_FRAMES", 10**9)
    clock = Clock()
    cfg_crc = calmodel.IDENTITY.config().crc
    connects = 0

    def connect() -> Transport:
        nonlocal connects
        connects += 1
        return _LiveStatusTransport(cfg_crc, clock, drop_after=15 if connects < 4 else None, hold_tgt=True)

    m = RealMachine(connect, calmodel.IDENTITY, clock, EventLog(), link_timeout=0.5)
    m.lock_wait = WRITE_WAIT_UNDER_LOAD
    m.open()
    errors: list[BaseException] = []
    done = threading.Event()
    q = np.zeros(wire.N)

    def sender() -> None:
        try:
            while not done.is_set():
                m.send(q, clock.now())
                time.sleep(0.0005)
        except BaseException as e:
            errors.append(e)

    def checker() -> None:
        try:
            while not done.is_set():
                now = clock.now() + 1.0
                st = Status(np.zeros(wire.N), np.full(wire.N, now), "off", ("off",) * wire.N, None, False, now, 0.0)
                msg = wire.StatusMsg(1, st, 0xF00D, cfg_crc, qok=(1 << wire.N) - 1, tgt=0, ack=0)
                m.link.check_heard(msg, now)
        except BaseException as e:
            errors.append(e)

    try:
        t_send = threading.Thread(target=sender)
        t_chk = threading.Thread(target=checker)
        t_send.start()
        t_chk.start()
        deadline = time.monotonic() + 5.0
        while connects < 4 and time.monotonic() < deadline:
            time.sleep(0.01)
        done.set()
        t_send.join(5.0)
        t_chk.join(5.0)
        assert not t_send.is_alive() and not t_chk.is_alive()
    finally:
        m.close(stop=False)

    assert not errors
    assert connects >= 4
    assert m.stats["sent"] > 0


def test_linkwatch_accepts_both_dict_and_callable_snapshot():
    """Backwards compatibility: LinkWatch works with a plain dict or LinkCore.stats_snapshot callable."""
    log = EventLog()
    w_dict = LinkWatch(log, lambda: [], {"sent": 7})
    w_dict.snapshot("fault_a")
    w_fn = LinkWatch(log, lambda: [], lambda: {"sent": 9})
    w_fn.snapshot("fault_b")
    snaps = [e for e in log.events("fault_snapshot")]
    assert len(snaps) == 2
    assert snaps[0]["link"] == {"sent": 7}
    assert snaps[1]["link"] == {"sent": 9}
    log.close()


class _GatedFailFile:
    """File proxy that pauses inside write #1 until released (forcing producer queue.Full), then fails on write #2."""

    def __init__(self, inner, in_first: threading.Event, release_first: threading.Event):
        self.inner = inner
        self.in_first = in_first
        self.release_first = release_first
        self.calls = 0

    def write(self, data: bytes) -> int:
        self.calls += 1
        if self.calls == 1:
            self.in_first.set()
            assert self.release_first.wait(5.0)
            return self.inner.write(data)
        raise OSError("disk full")

    def close(self) -> None:
        self.inner.close()


def test_rawlog_dropped_count_is_exact_under_concurrent_producer_and_writer_drops(tmp_path: Path, monkeypatch):
    """N7: concurrent producer queue.Full overflows and writer-side write failures never lose increments in RawLog.dropped_count()."""
    clock = Clock()
    in_first, release_first = threading.Event(), threading.Event()
    tiny = eventlog.RawLog(tmp_path / "tiny.raw", clock, queued=1)
    assert tiny.file is not None
    monkeypatch.setattr(tiny, "file", _GatedFailFile(tiny.file, in_first, release_first))
    # Seed 1 record so the writer thread enters write #1 and pauses while producers overflow queued=1.
    tiny.add(eventlog.DOWN, b"seed" * 16)
    assert in_first.wait(5.0)

    barrier = threading.Barrier(5)
    n_per = 40
    errors: list[BaseException] = []

    def producer() -> None:
        try:
            barrier.wait(5.0)
            for _ in range(n_per):
                tiny.add(eventlog.DOWN, b"x" * 64)
        except BaseException as e:
            errors.append(e)

    threads = [threading.Thread(target=producer) for _ in range(4)]
    for t in threads:
        t.start()
    barrier.wait(5.0)
    # Release write #1 while producers are actively overflowing queued=1 so writer-side OSError drops contend on _count_lock.
    release_first.set()
    for t in threads:
        t.join(10.0)
        assert not t.is_alive()
    tiny.close()
    assert not errors
    written = sum(1 for _ in eventlog.read_raw(tmp_path / "tiny.raw"))
    assert written == 1
    assert tiny.errors == 1
    assert tiny.dropped_count() == 4 * n_per
    assert written + tiny.dropped_count() == 1 + 4 * n_per
