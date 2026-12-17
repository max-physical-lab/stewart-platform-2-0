"""The Rust raw-log writer (rtcore/crates/sp2-daemon/src/rawlog.rs) and host/link/linklog.py agree on the segment bytes.

tests/fixtures/rawlog/ holds the golden segments both sides test against: two records in segment 0 and one in segment 1,
in the `<dBI` record layout (link time, direction, payload length, payload). The Rust test checks that its writer produces
these bytes; this file checks that `read_raw` reads them back as the same records."""

import ctypes
import ctypes.util
import struct
import time
from pathlib import Path

import pytest

from host.link.linklog import DOWN, UP, read_raw, segments
from tests.allowance import allowed

FIXTURES = Path(__file__).parent / "fixtures" / "rawlog"
BASE = FIXTURES / "link-golden.jsonl.raw"
HEAD = struct.Struct("<dBI")
RECORDS = [(0.25, DOWN, b"\x01\x02"), (0.5, UP, b"\xaa\xbb\xcc"), (1.0, DOWN, b"")]


def test_read_raw_reads_the_golden_segments_in_order():
    assert [p.name for p in segments(BASE)] == ["link-golden.jsonl.raw.0", "link-golden.jsonl.raw.1"]
    assert list(read_raw(BASE)) == RECORDS


def test_golden_bytes_are_the_head_layout():
    seg0 = b"".join(HEAD.pack(t, d, len(p)) + p for t, d, p in RECORDS[:2])
    seg1 = HEAD.pack(RECORDS[2][0], RECORDS[2][1], 0)
    assert (FIXTURES / "link-golden.jsonl.raw.0").read_bytes() == seg0
    assert (FIXTURES / "link-golden.jsonl.raw.1").read_bytes() == seg1


class _Timespec(ctypes.Structure):
    _fields_ = [("sec", ctypes.c_long), ("nsec", ctypes.c_long)]


@pytest.mark.needs_host("macos", "CLOCK_MONOTONIC_RAW is the clock time.monotonic() reads only on macOS")
@allowed(premise="a linux host reads NTP-slewed clocks: its MONOTONIC_RAW drifts from time.monotonic() over uptime")
def test_rust_clock_is_the_clock_time_monotonic_reads():
    # rawlog.rs `monotonic_s` reads CLOCK_MONOTONIC_RAW (4); CPython's time.monotonic() must read that same clock, or
    # every raw record would sit a constant offset away from the event log's link time. Two readings of the raw clock
    # bracket one reading of time.monotonic(): on the same clock it falls between them.
    libc = ctypes.CDLL(ctypes.util.find_library("c"))
    ts = _Timespec()
    assert libc.clock_gettime(4, ctypes.byref(ts)) == 0
    before = ts.sec + ts.nsec * 1e-9
    mono = time.monotonic()
    assert libc.clock_gettime(4, ctypes.byref(ts)) == 0
    after = ts.sec + ts.nsec * 1e-9
    assert before <= mono <= after
