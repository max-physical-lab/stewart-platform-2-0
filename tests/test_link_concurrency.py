"""Concurrency guarantees for LinkCore.stats, sent_times, and RawLog.dropped (N2, N7, N10)."""

from __future__ import annotations

import threading
import time
from pathlib import Path

import numpy as np

from host.link import calmodel, linkcore, linklog, wire
from host.link.linkio import Clock, EventLog, Transport
from host.link.linkwatch import LinkWatch


class _StubTransport(Transport):
    """Minimal transport for LinkCore concurrency tests: writes succeed, reads return empty."""

    def __init__(self, delay_s: float = 0.0):
        self.delay_s = delay_s
        self.closed = False

    def read(self, timeout: float) -> bytes:
        return b""

    def write(self, data: bytes) -> None:
        if self.delay_s:
            time.sleep(self.delay_s)

    def close(self) -> None:
        self.closed = True


def _make_link(delay_s: float = 0.0) -> linkcore.LinkCore:
    tp = _StubTransport(delay_s=delay_s)
    core = linkcore.LinkCore(lambda: tp, calmodel.IDENTITY, Clock(), EventLog(), linkcore.LINK_TIMEOUT)
    core.tp = tp
    return core


def test_linkcore_stats_snapshot_handles_concurrent_writes_and_key_inserts(monkeypatch):
    """N2: concurrent write-stall counter updates, key inserts, and stats_snapshot() never raise or lose updates."""
    monkeypatch.setattr(linkcore, "WRITE_STALL_S", 0.0)
    core = _make_link(delay_s=0.0005)
    errors: list[BaseException] = []
    done = threading.Event()
    n_writers, per_writer = 4, 25

    def writer(wid: int) -> None:
        try:
            for k in range(per_writer):
                core.write(wire.Target(float(k), np.zeros(wire.N)))
                if k % 5 == 0:
                    core.rtt.ack.sent((wid * 100 + k) & 0xFFFF, core.clock.now())
        except BaseException as e:
            errors.append(e)

    def reader() -> None:
        try:
            while not done.is_set():
                snap = core.stats_snapshot()
                assert isinstance(snap["write_stall_n"], int)
                core.watch.snapshot("test")
        except BaseException as e:
            errors.append(e)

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
    assert not errors
    snap = core.stats_snapshot()
    assert snap["write_stall_n"] == n_writers * per_writer
    assert snap["write_stall_max_ms"] >= 0.0
    core.log.close()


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


def test_rawlog_dropped_count_is_exact_under_concurrent_full_queue(tmp_path: Path):
    """N7: concurrent producer overflows and writer drops do not lose increments in RawLog.dropped_count()."""
    clock = Clock()
    log = EventLog(tmp_path / "link.jsonl", clock, raw=True)
    raw = log.raw
    assert raw is not None
    # Stop the writer thread cleanly by closing the underlying file on a tiny queue to force deterministic overflows.
    raw.close()
    tiny = linklog.RawLog(tmp_path / "tiny.raw", clock, queued=1)
    # Pause the writer by holding a failing file or saturating the queue from multiple producers.
    barrier = threading.Barrier(4)
    n_per = 100
    errors: list[BaseException] = []

    def producer() -> None:
        try:
            barrier.wait(5.0)
            for _ in range(n_per):
                tiny.add(linklog.DOWN, b"x" * 64)
        except BaseException as e:
            errors.append(e)

    threads = [threading.Thread(target=producer) for _ in range(4)]
    for t in threads:
        t.start()
    for t in threads:
        t.join(10.0)
        assert not t.is_alive()
    tiny.close()
    assert not errors
    written = sum(1 for _ in linklog.read_raw(tmp_path / "tiny.raw"))
    assert written + tiny.dropped_count() == 4 * n_per
    log.close()
