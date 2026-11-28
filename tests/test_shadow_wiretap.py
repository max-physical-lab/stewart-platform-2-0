"""The shadow's wire tap (host/shadow/wiretap.py): a bounded ring that counts what it drops and never raises; drained in order."""

from host.shadow.wiretap import DOWN, UP, WireTap


class Clock:
    def __init__(self):
        self.t = 0.0

    def now(self):
        self.t += 0.001
        return self.t


def test_full_tap_drops_and_counts_never_raises():
    tap = WireTap(Clock(), cap=3)
    for i in range(5):
        tap.down(bytes([i]))
    assert len(tap) == 3 and tap.dropped == 2 and tap.taken == 3
    assert [r[2] for r in tap.drain()] == [b"\x00", b"\x01", b"\x02"]  # the oldest kept, the newest dropped

    class Broken:
        def now(self):
            raise RuntimeError("a clock that fails")
    bad = WireTap(Broken())
    bad.up(b"x")  # never raises: counted
    assert bad.dropped == 1 and len(bad) == 0


def test_drain_order_and_stamps():
    tap = WireTap(Clock())
    tap.down(b"a")
    tap.up(b"b")
    tap.down(bytearray(b"c"))  # a copy kept, as bytes
    first = tap.drain(2)
    assert [(d, b) for _, d, b in first] == [(DOWN, b"a"), (UP, b"b")]
    rest = tap.drain()
    assert [(d, b) for _, d, b in rest] == [(DOWN, b"c")] and isinstance(rest[0][2], bytes)
    stamps = [t for t, _, _ in first + rest]
    assert stamps == sorted(stamps) and len(set(stamps)) == 3
    assert tap.drain() == []
