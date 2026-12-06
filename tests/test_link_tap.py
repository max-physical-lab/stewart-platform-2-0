"""The wire tap on the link (host/link/linkcore.py `tap`): it sees exactly the raw log's bytes, both directions, in order, at the same
link time; with no tap the link runs as before. Against the scripted G474 (tests/fake_g474.py) and a stub pipe (tests/linkkit.py)."""

import time

import numpy as np

from host.link import wire
from host.link.calmodel import IDENTITY
from host.link.linkio import Clock, EventLog
from host.link.wiremsg import Status
from host.machine.realmachine import RealMachine
from host.link.wiretap import DOWN, UP, WireTap
from tests.fake_g474 import FakeG474
from tests.linkkit import IDENTITY_CRC, Sender, StubPipe


class Raw:
    """The raw log's interface (host/link/linklog.py RawLog down/up), kept in memory with the same clock."""

    def __init__(self, clock):
        self.clock, self.recs, self.dropped = clock, [], 0

    def down(self, data):
        self.recs.append((self.clock.now(), DOWN, bytes(data)))

    def up(self, data):
        self.recs.append((self.clock.now(), UP, bytes(data)))

    def dropped_count(self) -> int:
        return self.dropped

    def close(self):
        pass


def test_tap_sees_exactly_the_raw_logs_bytes():
    g = FakeG474(state="off")
    clock = Clock()
    log = EventLog(clock=clock)
    log.raw = raw = Raw(clock)  # pyright: ignore[reportAttributeAccessIssue] — a stand-in with RawLog's interface
    m = RealMachine(g.connect, IDENTITY, clock, log, link_timeout=0.5)
    m.tap = tap = WireTap(clock)
    m.open()
    try:
        with Sender(m):
            time.sleep(0.3)
    finally:
        m.close()
        g.close()
    got = tap.drain()
    assert tap.dropped == 0 and len(got) == len(raw.recs) > 100
    assert {d for _, d, _ in got} == {DOWN, UP}
    assert [(d, b) for _, d, b in got] == [(d, b) for _, d, b in raw.recs]  # the same bytes, directions, order
    assert max(abs(a[0] - b[0]) for a, b in zip(got, raw.recs, strict=True)) < 1e-3


def test_no_tap_is_free():
    """No tap (the default): a TARGET goes down as before; the tap is one attribute load on the write and read paths."""
    pipe = StubPipe()
    m = RealMachine(lambda: pipe, IDENTITY, Clock(), EventLog(), link_timeout=0.05)
    assert m.tap is None
    m.link.tp, m.link.lost, m.link.up = pipe, None, True
    st = Status(np.zeros(6), np.zeros(6), "on", ("on",) * 6, None, False, 0.0, 0.0)
    m.link.msg = wire.StatusMsg(1, st, 0xF00D, IDENTITY_CRC)
    m.link.rx = m.clock.now()
    m.send(np.zeros(6), m.clock.now())
    assert [type(x) for x in pipe.sent()] == [wire.Target]
    m.tap = tap = WireTap(m.clock)  # attached: the same write, now also in the tap
    m.send(np.zeros(6), m.clock.now())
    assert len(pipe.sent()) == 2 and [b for _, _, b in tap.drain()] == pipe.written[1:]
