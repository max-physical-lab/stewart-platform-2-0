"""The clock's shared records (host/base/clockfile.py): a reader never sees a record torn, and no read waits unbounded on a stopped writer.

Two `Records` objects on one file are two open file descriptions, so the file's flock excludes them as it excludes two processes: the
test drives a writer and a reader through it from two threads, each with its own object, the way the hub and the emulator do.
"""

import fcntl
import os
import threading
import time

import numpy as np
import pytest

from host.base import clockfile
from host.base.clockfile import Records
from tests.waiting import wait_until


def _file(tmp_path, n: int = 8) -> str:
    path = str(tmp_path / "records")
    Records(path, n)  # (made fresh, zeroed)
    return path


def test_a_reader_never_sees_a_writers_record_torn(tmp_path):
    """The writer's values satisfy b = 2a, c = 3a at every write; a torn read breaks that. Reads and writes interleave for a while."""
    path = _file(tmp_path)
    writer, reader = Records(path, 8), Records(path, 8)
    stop = threading.Event()
    failures: list = []
    counts = {
        "written": 0,
        "refused": 0,
        "checked": 0,
    }  # a refused write is the contract (write returns False past its wait): counted, not a failure

    def write() -> None:
        k = 0
        while not stop.is_set():
            k += 1
            counts["written" if writer.write(4, (float(k), 2.0 * k, 3.0 * k)) else "refused"] += 1

    def read() -> None:
        while not stop.is_set():
            _, a, b, c = reader.read(4)  # (a = k, b = 2k, c = 3k for the k of one write)
            if a:
                counts["checked"] += 1
                if b != 2.0 * a or c != 3.0 * a:
                    failures.append((a, b, c))

    threads = [threading.Thread(target=write), threading.Thread(target=read)]
    for t in threads:
        t.start()
    try:
        wait_until(
            lambda: counts["written"] >= 2000 and counts["checked"] >= 2000 and not failures,
            120,
            "2000 writes and 2000 checked reads (a hang guard: the loop ends on the counts)",
        )
    finally:
        stop.set()
        for t in threads:
            t.join()
    assert not failures, failures[:5]


def test_a_read_past_the_bound_returns_the_last_value_read_not_zeros(tmp_path):
    path = _file(tmp_path)
    writer, reader = Records(path, 8), Records(path, 8)
    writer.write(4, (7.0, 8.0, 9.0))
    assert reader.read(4) == (1.0, 7.0, 8.0, 9.0)  # (version 1)
    holder = os.open(path, os.O_RDWR)  # a writer stopped holding the file
    fcntl.flock(holder, fcntl.LOCK_EX)
    try:
        t0 = time.monotonic()
        assert reader.read(4) == (1.0, 7.0, 8.0, 9.0)
        assert (
            time.monotonic() - t0 < clockfile.RECORD_FIRST_WAIT
        )  # (one try: a known record never waits on a held lock; a waiting read would take that long)
        assert writer.write(4, (0.0, 0.0, 0.0), wait=0.0) is False  # a write the lock keeps out says so
    finally:
        fcntl.flock(holder, fcntl.LOCK_UN)
        os.close(holder)


def test_a_record_never_read_raises_past_the_first_wait_and_is_not_zeros(tmp_path, monkeypatch):
    path = _file(tmp_path)
    monkeypatch.setattr(clockfile, "RECORD_FIRST_WAIT", 0.05)  # (the bound, shortened for the test)
    holder = os.open(path, os.O_RDWR)
    fcntl.flock(holder, fcntl.LOCK_EX)
    try:
        with pytest.raises(OSError, match="never read"):
            Records(path, 8).read(0)
    finally:
        fcntl.flock(holder, fcntl.LOCK_UN)
        os.close(holder)


def test_a_record_is_read_once_the_lock_is_free_again(tmp_path):
    path = _file(tmp_path)
    Records(path, 8).write(0, (1.0, 2.0, 3.0))
    assert Records(path, 8).read(0) == (1.0, 1.0, 2.0, 3.0)  # (version 1: the first write)


def test_a_read_is_a_slice_of_a_plain_array_over_the_files_memory(tmp_path):
    """#406: the emulator and the hub read the clock at 10^4 reads a second between them; a slice of the memmap builds a memmap each time
    (its __array_finalize__ was most of a read). The plain view is the same bytes: the other object's write shows in it, in the same floats."""
    path = _file(tmp_path)
    a, b = Records(path, 8), Records(path, 8)
    assert type(a.view) is np.ndarray and np.shares_memory(a.view, a.arr)
    assert a.write(4, (1.5, 2.5, 3.5))
    assert b.read(4) == (1.0, 1.5, 2.5, 3.5) and all(type(x) is float for x in b.read(4))
    a.detach()  # (its own copy from now on: the view follows it)
    assert type(a.view) is np.ndarray and not np.shares_memory(a.view, b.view) and a.read(4) == (1.0, 1.5, 2.5, 3.5)
