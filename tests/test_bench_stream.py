"""Exercise transport arbitration without opening a physical serial device."""
import threading
import time
from collections import deque
from typing import Any, cast

from bench.bridge import Bridge


class Serial:
    def __init__(self):
        self.lines = []

    def write(self, data):
        self.lines.append(data)
        return len(data)


def bridge():
    br = cast(Any, Bridge.__new__(Bridge))
    br.ser = Serial()
    br._cond = threading.Condition()
    br._write_lock = threading.RLock()
    br._stream_query_lock = threading.Lock()
    br._stream_querying = False
    br._pending = []
    br._recent = deque(maxlen=256)
    br._frame_seq = 0
    br.cap = None
    br.error = None
    br.tainted = False
    return br


def receive(br, line):
    with br._cond:
        br._handle(line)
        br._cond.notify_all()


def test_skips_stale_target_until_bridge_ack():
    br = bridge()
    assert br.try_stream(3, bytes.fromhex("f501"), "F5")
    assert not br.try_stream(3, bytes.fromhex("f502"), "F5")
    receive(br, "K 100 f501")
    assert br.try_stream(3, bytes.fromhex("f503"), "F5")
    assert br.ser.lines == [b"T 3 f501\n", b"T 3 f503\n"]


def test_read_excludes_targets_and_matches_reply():
    br = bridge()
    result = []
    thread = threading.Thread(target=lambda: result.append(br.stream_query(3, b"\x31\x34", 0x31, threading.Event())))
    thread.start()
    deadline = time.monotonic() + 1
    while not br.ser.lines and time.monotonic() < deadline:
        time.sleep(0.001)
    assert br.ser.lines == [b"Q 3 3134\n"]
    assert not br.try_stream(3, b"\xf5\x01", "F5")
    receive(br, "K 100 3134")
    receive(br, "F 3 3100000000000034 120")
    thread.join(1)
    assert result == [(120, bytes.fromhex("3100000000000034"))]
    assert br.try_stream(3, b"\xf5\x01", "F5")


def test_timeout_taints_connection():
    br = bridge()
    assert br.stream_query(3, b"\x31\x34", 0x31, threading.Event()) is None
    assert br.tainted
