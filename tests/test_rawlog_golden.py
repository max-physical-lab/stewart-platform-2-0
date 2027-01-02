"""The Rust raw-log writer (rtcore/crates/sp2-daemon/src/rawlog.rs) and host/base/eventlog.py agree on the segment bytes.

tests/fixtures/rawlog/ holds the golden segments both sides test against: two records in segment 0 and one in segment 1,
in the `<dBI` record layout (link time, direction, payload length, payload). The Rust test checks that its writer produces
these bytes; this file checks that `read_raw` reads them back as the same records."""

import ctypes
import ctypes.util
import struct
import time
from pathlib import Path

import numpy as np
import pytest

from host.base.eventlog import DOWN, UP
from host.base.rawread import read_raw, segments
from tests.rawreplay import replay
from host.link import wire
from tests.allowance import allowed
from host.base.machines import STEWART

FIXTURES = Path(__file__).parent / "fixtures" / "rawlog"
BASE = FIXTURES / "link-golden.jsonl.raw"
REPLAY = FIXTURES / "link-replay.jsonl.raw"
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


def _frame(msg: object) -> bytes:
    return wire.encode(msg, STEWART)  # pyright: ignore[reportUnknownMemberType] -- wire.encode is untyped


def test_replay_decodes_the_golden_wire_frames():
    """The records of `link-replay` are real wire frames (a TARGET down, a REPLY up). The Rust test writes the same records
    and must reproduce these bytes; here `replay`, the shadow's decoder, gives back the messages they were encoded from."""
    down = wire.Target(tag=0.5, q=np.zeros(6))
    up = wire.Reply(seq=3, ok=True, text="")
    records = [(0.5, DOWN, _frame(down)), (0.75, UP, _frame(up))]
    assert [p.name for p in segments(REPLAY)] == ["link-replay.jsonl.raw.0"]
    assert (FIXTURES / "link-replay.jsonl.raw.0").read_bytes() == b"".join(
        HEAD.pack(t, d, len(p)) + p for t, d, p in records
    )
    assert list(read_raw(REPLAY)) == records
    got = list(replay(REPLAY))
    assert [(t, d) for t, d, _ in got] == [(0.5, DOWN), (0.75, UP)]
    target, reply = got[0][2], got[1][2]
    assert isinstance(target, wire.Target) and isinstance(reply, wire.Reply)
    assert target.tag == down.tag and np.array_equal(target.q, down.q)
    assert reply == up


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
