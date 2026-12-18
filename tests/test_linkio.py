"""What the link stands on (host/link/linkio.py, host/base/eventlog.py): one process on the port, a short write timeout, the raw log."""

import gzip
import hashlib
import os
import threading
import time
import tty
from typing import cast

import numpy as np
import pytest

from host.base import eventlog
from host.link import wire
from host.base.fdwrite import WRITE_TIMEOUT
from host.base.linkvocab import LinkClosed
from host.link.linkio import SerialTransport
from host.base.clock import Clock
from host.emu.ptyio import FdTransport
from host.base.eventlog import EventLog
from host.base.eventlog import DOWN, UP, RawLog, read_raw, segments
from host.link.linklog import replay


@pytest.fixture
def pty():
    master, slave = os.openpty()
    tty.setraw(slave)
    yield os.ttyname(slave), master, slave
    for fd in (master, slave):
        os.close(fd)


def test_a_second_process_on_the_port_is_refused_with_a_message_not_a_second_writer(pty):
    device = pty[0]
    first = SerialTransport(device)
    try:
        assert first.port.exclusive is True
        with pytest.raises(LinkClosed, match="already open in another process"):
            SerialTransport(device)
    finally:
        first.close()
    SerialTransport(device).close()  # (released with the first: a reconnect gets it back)


def test_the_serial_write_timeout_is_a_few_milliseconds_not_the_ticks_200():
    assert 0.001 <= WRITE_TIMEOUT <= 0.01
    assert FdTransport(-1, own=False).write_timeout == WRITE_TIMEOUT


def _fill_a_pipe_nobody_reads(tp: FdTransport) -> None:
    """Writes until the pipe is full: link trouble (LinkClosed), inside the hang guard."""
    t0 = time.monotonic()
    with pytest.raises(LinkClosed):
        for _ in range(10_000):  # (a pipe holds 64 KB at most)
            tp.write(b"x" * 1024)
    assert (
        time.monotonic() - t0 < 500 * WRITE_TIMEOUT
    )  # hang guard: the pipe fills in ~64 writes, then one write timeout


def test_a_write_to_a_pipe_nobody_reads_is_link_trouble():
    r, w = os.pipe()
    os.set_blocking(w, False)
    tp = FdTransport(w, own=False)
    try:
        _fill_a_pipe_nobody_reads(tp)
        with pytest.raises(LinkClosed):
            tp.write(b"x" * 1024)  # (the full pipe again: link trouble again; how long it takes is the timing test's)
    finally:
        os.close(r)
        os.close(w)


@pytest.mark.timing  # a latency claim: a write into a full pipe gives up within 20 write timeouts (100 ms, a speed, so the quiet Mac's clock)
def test_a_write_to_a_full_pipe_gives_up_within_20_write_timeouts():
    r, w = os.pipe()
    os.set_blocking(w, False)
    tp = FdTransport(w, own=False)
    try:
        _fill_a_pipe_nobody_reads(tp)
        t1 = time.monotonic()
        with pytest.raises(LinkClosed):
            tp.write(b"x" * 1024)
        assert (
            time.monotonic() - t1 < 20 * WRITE_TIMEOUT
        )  # one write timeout (5 ms) and a 20x margin, not a stop-path wait
    finally:
        os.close(r)
        os.close(w)


def test_the_raw_log_keeps_every_frame_both_ways_across_rotations_and_replays(tmp_path):
    clock = Clock()
    log = EventLog(tmp_path / "link.jsonl", clock, raw=True, raw_segment=2000)
    assert log.raw is not None
    msgs = [wire.Target(i * 1e-3, np.full(6, 0.001 * i)) for i in range(120)]
    for m in msgs:
        log.raw.down(wire.encode(m))
    log.raw.up(wire.encode(wire.Reply(1, True)) + b"\x13\x37")  # (what the pipe gave: garbage kept too)
    log.close()
    segs = segments(tmp_path / "link.jsonl.raw")
    assert len(segs) > 3 and all(
        s.name.endswith(f".raw.{n}.gz") for n, s in enumerate(segs)
    )  # every segment stays (#1002), closed ones compressed
    assert not list(tmp_path.glob("*.part"))
    got = [(t, d, m) for t, d, m in replay(tmp_path / "link.jsonl.raw")]
    assert got[-1][1] == UP and isinstance(got[-1][2], wire.Reply)
    downs = [m for _, d, m in got if d == DOWN]
    assert len(downs) == 120 and cast(wire.Target, downs[-1]).tag == pytest.approx(msgs[-1].tag, abs=1e-9)
    raw = list(read_raw(tmp_path / "link.jsonl.raw"))
    assert [t for t, _, _ in raw] == sorted(t for t, _, _ in raw)


def test_each_segment_opens_with_a_wall_clock_line_that_maps_link_time(tmp_path):
    clock = Clock(
        scale=0.5
    )  # (link time at half the wall's rate: a mapping that ignores it is off by the elapsed time)
    before = time.time()
    log = EventLog(tmp_path / "link.jsonl", clock, raw=True, raw_segment=200)
    assert log.raw is not None
    for i in range(12):
        log.raw.down(wire.encode(wire.Target(i * 1e-3, np.zeros(6))))
    log.close()
    lines = log.events("clock")
    assert [e["segment"] for e in lines] == list(range(len(segments(tmp_path / "link.jsonl.raw")))) and len(lines) > 2
    assert all(before <= e["wall"] <= time.time() and e["scale"] == 0.5 for e in lines)
    t = clock.now() + 1.0
    assert eventlog.wall_time(log.events(), t) == pytest.approx(time.time() + 2.0, abs=0.05)
    assert eventlog.wall_time(log.events(), lines[1]["t"]) == lines[1]["wall"]
    assert eventlog.wall_time([{"t": 0.0, "kind": "session"}], 1.0) is None


def test_a_restarted_log_appends_new_segments_and_a_cut_record_is_skipped(tmp_path):
    clock = Clock()
    a = RawLog(tmp_path / "r.raw", clock)
    a.down(b"one")
    a.close()
    b = RawLog(tmp_path / "r.raw", clock)
    b.up(b"two")
    b.close()
    assert [(d, x) for _, d, x in read_raw(tmp_path / "r.raw")] == [(DOWN, b"one"), (UP, b"two")]
    seg = segments(tmp_path / "r.raw")[-1]
    part = seg.with_suffix(".part")  # a crashed host's last segment: never sealed, its last header cut mid-record
    left = gzip.decompress(seg.read_bytes()) + b"\x00" * 5
    part.write_bytes(left)
    seg.unlink()
    assert [x for _, _, x in read_raw(tmp_path / "r.raw")] == [b"one", b"two"]
    RawLog(tmp_path / "other.raw", clock).close()  # the next writer in the folder seals it, byte for byte
    assert not part.exists() and gzip.decompress(seg.read_bytes()) == left


def test_an_open_segment_is_a_part_file_that_no_other_writer_seals(tmp_path):
    clock = Clock()
    live = RawLog(tmp_path / "a.raw", clock)
    live.down(b"one")
    for _ in range(500):
        if (tmp_path / "a.raw.0.part").stat().st_size:
            break
        time.sleep(0.01)
    RawLog(tmp_path / "b.raw", clock).close()
    assert (tmp_path / "a.raw.0.part").exists() and not (tmp_path / "a.raw.0.gz").exists()
    live.close()
    assert not (tmp_path / "a.raw.0.part").exists() and [x for _, _, x in read_raw(tmp_path / "a.raw")] == [b"one"]


def test_a_segment_that_cannot_be_proven_compressed_keeps_its_original(tmp_path, monkeypatch):
    seg = tmp_path / "a.raw.0.part"
    seg.write_bytes(b"x" * 1000)
    monkeypatch.setattr(eventlog.gzip, "decompress", lambda data: b"other")
    eventlog.seal(seg)
    assert seg.read_bytes() == b"x" * 1000 and not (tmp_path / "a.raw.0.gz").exists()


def test_segments_are_read_from_the_state_dir_and_the_offload_disk_and_a_lost_one_is_said(tmp_path, monkeypatch):
    """Retention moves a log's segments one at a time: a reader of one folder replayed a part of the log as if it were all of it."""
    state, offload = tmp_path / "state", tmp_path / "offload"
    monkeypatch.setenv("SP2_STATE_DIR", str(state))
    monkeypatch.setenv("SP2_BACKUP_DEST", str(offload))
    log = RawLog(state / "links" / "l.raw", Clock(), segment=20)
    for word in (b"one", b"two", b"six"):
        log.down(word)
    log.close()
    (offload / "links").mkdir(parents=True)
    first = segments(state / "links" / "l.raw")[0]
    sha = hashlib.sha256(gzip.decompress(first.read_bytes())).hexdigest()
    (state / "RETAINED.sha256").write_text(f"{sha}  links/l.raw.0\n")
    first.rename(offload / "links" / first.name)
    for base in (state / "links" / "l.raw", offload / "links" / "l.raw"):
        assert [x for _, _, x in read_raw(base)] == [b"one", b"two", b"six"]
    (offload / "links" / first.name).unlink()
    with pytest.raises(FileNotFoundError, match="moved to the offload disk"):
        list(read_raw(state / "links" / "l.raw"))


def test_the_raw_writer_writes_a_backlog_in_batches_and_its_losses_show_in_the_link_stats(tmp_path):
    """#325: one write per record fell behind a loaded host (1 kHz STATUS and ESP lines) and its losses showed only at close. A backlog
    goes out joined (whole records, in order), and the drop count is in `health()`, which the link's stats (the frame) carry."""
    from host.base import eventlog

    clock = Clock()
    raw = RawLog(tmp_path / "r", clock)
    file, first, go, calls = raw.file, threading.Event(), threading.Event(), []

    class Held:  # the segment's file, its first write held until a backlog has built
        def write(self, b: bytes) -> int:
            calls.append(len(b))
            if len(calls) == 1:
                first.set()
                assert go.wait(5)
            assert file is not None
            return file.write(b)

        def close(self) -> None:
            assert file is not None
            file.close()

    raw.file = Held()  # pyright: ignore[reportAttributeAccessIssue] (a stand-in with the file's write and close)
    raw.up(b"0")
    assert first.wait(5)
    for i in range(1, 1001):
        raw.up(str(i).encode())
    go.set()
    raw.close()
    assert [x for _, _, x in read_raw(tmp_path / "r")] == [str(i).encode() for i in range(1001)] and raw.dropped == 0
    assert len(calls) <= 1 + -(-1000 // eventlog.BATCH)  # (the held one, then the backlog in batches)
    log = EventLog(tmp_path / "e.jsonl", clock, raw=True)
    assert log.health() == {"log_errors": 0, "raw_dropped": 0}
    log.close()


def test_a_pty_that_says_ready_and_then_would_block_is_not_a_closed_pipe(monkeypatch):
    """EAGAIN after select said ready (a pty does it under load): a read is 'nothing yet', a write waits within its timeout, and only
    a write that stays blocked is link trouble."""
    r, w = os.pipe()
    write_timeout = 0.05
    tp = FdTransport(w, own=False, write_timeout=write_timeout)
    rd = FdTransport(r, own=False)
    real_read, real_write = os.read, os.write
    n = {"read": 0, "write": 0}

    def read(fd, size):
        if fd != r:  # (pytest's own capture reads and writes through os too)
            return real_read(fd, size)
        n["read"] += 1
        if n["read"] == 1:
            raise BlockingIOError(11, "Resource temporarily unavailable")
        return real_read(fd, size)

    def write(fd, data):
        if fd != w:
            return real_write(fd, data)
        n["write"] += 1
        if n["write"] <= 2:
            raise BlockingIOError(11, "Resource temporarily unavailable")
        return real_write(fd, data)

    try:
        os.write(w, b"hi")
        monkeypatch.setattr(os, "read", read)
        monkeypatch.setattr(os, "write", write)
        assert rd.read(0.1) == b"" and rd.read(0.1) == b"hi"  # (not LinkClosed)
        tp.write(b"abc")  # two EAGAINs, then through
        assert n["write"] == 3 and real_read(r, 16) == b"abc"
        monkeypatch.setattr(
            os,
            "write",
            lambda fd, data: (_ for _ in ()).throw(BlockingIOError(11, "again")) if fd == w else real_write(fd, data),
        )
        t0 = time.monotonic()
        with pytest.raises(LinkClosed, match="write stuck"):
            tp.write(b"abc")  # blocked for good: link trouble after the timeout, not an exception of another kind
        assert (
            0.8 * write_timeout < time.monotonic() - t0 < 500 * write_timeout
        )  # it waited (most of) its timeout; the upper is a hang guard
        drop = FdTransport(w, own=False, drop_when_full=True)
        with pytest.raises(LinkClosed, match="full"):
            drop.write(b"abc")
    finally:
        monkeypatch.undo()
        os.close(r)
        os.close(w)


def test_a_port_whose_fileno_is_no_int_is_a_closed_link_not_a_reader_crash():
    """select on a fileno() that is None (a closed or replaced port) raises TypeError: the read is the link's only way to learn the port is gone,
    so it is LinkClosed, not a traceback out of the link reader (#414)."""

    class Port:
        def fileno(self):
            return None

    with pytest.raises(LinkClosed, match="x"):
        SerialTransport.over(Port(), "x").read(0.0)
