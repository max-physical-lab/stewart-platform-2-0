"""host/base/eventlog.py EventLog (#1127): `add` is called from the link's tick and reader, so it never waits on the disk. The file is written
by one thread from a bounded queue; the ring keeps every event; what the file could not take is counted."""

import json
import logging
import threading
import time
from typing import Any, cast

import pytest

from host.base import eventlog
from host.base.clock import Clock
from host.base.eventlog import EventLog, RawLog


STALL_S = 10.0  # s a write of the stalled file blocks


class _Stalled:
    """A file whose write blocks (a stalled volume) until released."""

    def __init__(self):
        self.release, self.got = threading.Event(), []

    def write(self, text: str) -> int:
        self.release.wait(STALL_S)
        self.got.append(text)
        return len(text)

    def close(self) -> None:
        pass


def test_a_stalled_disk_does_not_hold_add(tmp_path):
    log = EventLog(tmp_path / "events.jsonl")
    stalled = _Stalled()
    log.file = cast(Any, stalled)  # (the writer thread reads the file at each batch)
    t0 = time.monotonic()
    for i in range(50):
        log.add("tick", i=i)
    assert time.monotonic() - t0 < STALL_S / 2, "add waited on the file"  # (one blocked write alone is STALL_S)
    assert len(log.events("tick")) == 50  # (the ring has them all)
    stalled.release.set()
    log.close()
    assert sum(x.count("\n") for x in stalled.got) == 50  # and the file gets them once the disk answers


def test_lines_the_writer_is_too_far_behind_for_are_counted_not_waited_for(tmp_path, monkeypatch):
    monkeypatch.setattr(eventlog, "EVENT_QUEUE", 3)
    log = EventLog(tmp_path / "events.jsonl")
    stalled = _Stalled()
    log.file = cast(Any, stalled)
    log.add("first")  # (taken by the writer, which then blocks in its write)
    deadline = time.monotonic() + 5.0
    while log.q.qsize() and time.monotonic() < deadline:
        time.sleep(0.01)
    for i in range(10):
        log.add("tick", i=i)
    assert (
        log.health()["log_errors"] == 7 and len(log.events("tick")) == 10
    )  # (3 queued, 7 over the bound; the ring has all)
    stalled.release.set()
    log.close()


def test_close_writes_what_is_queued(tmp_path):
    path = tmp_path / "events.jsonl"
    log = EventLog(path)
    for i in range(100):
        log.add("tick", i=i)
    log.close()
    assert [json.loads(x)["i"] for x in path.read_text().splitlines()] == list(range(100))


def test_a_write_error_closes_the_file_and_counts_the_rest(tmp_path):
    log = EventLog(tmp_path / "events.jsonl")

    class Broken:
        def write(self, _text):
            raise OSError(28, "No space left on device")

        def close(self):
            pass

    log.file = cast(Any, Broken())
    log.add("a")
    deadline = time.monotonic() + 5.0
    while log.file is not None and time.monotonic() < deadline:
        time.sleep(0.01)
    assert log.file is None and log.failed
    log.add("b")
    assert len(log.events()) == 2 and log.health()["log_errors"] >= 2
    log.close()


@pytest.mark.parametrize("path", [None])
def test_a_log_without_a_file_has_no_writer(path):
    log = EventLog(path)
    log.add("x")
    assert log.thread is None and log.events("x")
    log.close()


def test_close_counts_and_says_the_lines_a_stuck_writer_left_queued(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(eventlog, "CLOSE_WAIT", STALL_S / 50)
    log = EventLog(tmp_path / "events.jsonl")
    stalled = _Stalled()
    log.file = cast(Any, stalled)
    log.add("first")  # (taken by the writer, which then blocks in its write)
    deadline = time.monotonic() + 5.0
    while log.q.qsize() and time.monotonic() < deadline:
        time.sleep(0.01)
    for i in range(4):
        log.add("tick", i=i)
    with caplog.at_level(logging.ERROR, logger="host.link"):
        log.close()
    assert log.health()["log_errors"] == 4, "the lines the stuck writer left queued were dropped without being counted"
    assert any("4 queued line" in r.getMessage() for r in caplog.records), [r.getMessage() for r in caplog.records]
    stalled.release.set()
    if log.thread is not None:
        log.thread.join(STALL_S)  # (the writer ends on the sentinel close left)


class _StalledRaw:
    """A raw segment file whose write blocks (a stalled volume) until released."""

    def __init__(self):
        self.release, self.got = threading.Event(), []

    def write(self, data: bytes) -> int:
        self.release.wait(STALL_S)
        self.got.append(data)
        return len(data)

    def close(self) -> None:
        pass


def test_close_counts_and_says_the_records_a_stuck_raw_writer_left_queued(tmp_path, monkeypatch, caplog):
    monkeypatch.setattr(eventlog, "CLOSE_WAIT", STALL_S / 50)
    log = RawLog(tmp_path / "link.raw", Clock(), queued=8)
    stalled = _StalledRaw()
    log.file = cast(Any, stalled)  # (the writer thread reads the file at each batch)
    log.down(b"first")  # (taken by the writer, which then blocks in its write)
    deadline = time.monotonic() + 5.0
    while log.q.qsize() and time.monotonic() < deadline:
        time.sleep(0.01)
    for i in range(4):
        log.up(f"r{i}".encode())
    with caplog.at_level(logging.ERROR, logger="host.link"):
        log.close()
    assert log.dropped_count() == 4, "the records the stuck writer left queued were dropped without being counted"
    said = [r.getMessage() for r in caplog.records if "4 queued record" in r.getMessage()]
    assert len(said) == 1, [r.getMessage() for r in caplog.records]
    stalled.release.set()
    log.thread.join(STALL_S)  # (the writer ends on the sentinel close left)
    assert log.dropped_count() == 4  # (the in-flight record was written once the disk answered, not dropped)
    assert len(stalled.got) == 1 and stalled.got[0].endswith(b"first")
